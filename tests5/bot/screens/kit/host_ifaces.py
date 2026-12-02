"""Интерфейсы сервера сверх основного для модели хоста стенда: второй интерфейс под переезд профилей.

Интерфейс заводится так же, как на хосте: заданием `ifdefine` (`iface.define`), чей исход — порт приёма — читается
`iface.define_result`; задание кончается сразу удачно (шагов на хосте у стенда нет), поэтому идущих заданий нет
никогда. Пиры, адреса и рукопожатия — по имени интерфейса, как у основного: опрос трафика ходит по всем
интерфейсам из `iface.names`, и рукопожатие двойника мир ставит его пиру здесь.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any

from awgbot.core.host.model import AwgGen
from awgbot.core.iface.model import ConfHead, Defined, Handshake, Params, Peer, PeerState, Started
from awgbot.core.job.model import Job, JobId
from awgbot.core.unit.model import UnitState
from awgbot.proto.types import Bytes, IfAddr4, IfName, Net4, Port, WgKey

FREE_PORT = 51821                              # «случайный высокий» порт, который выбрала бы служба хоста


@dataclass
class Window:
    """Второй интерфейс в ядре: подсеть (первые три октета), порт приёма, ключ и пиры (открытый ключ → пир)."""
    prefix: str
    port: int
    pub: str
    peers: dict[str, Any] = field(default_factory=dict)      # открытый ключ → `host.Live`


@dataclass
class IfacesHost:
    """Интерфейсы сервера сверх основного и файл поколения AmneziaWG хоста. `jobs` — общий с моделью сервера
    перечень заданий (номер → вид): номера заданий у службы хоста одни на все виды."""
    ifaces: dict[str, Window] = field(default_factory=dict)
    jobs: dict[str, str] = field(default_factory=dict)
    made: dict[str, str] = field(default_factory=dict)        # номер задания `ifdefine` → имя интерфейса
    applied: int = 1                                          # поколение основного интерфейса (файла нет — первое)

    def __contains__(self, iface: str) -> bool:
        return iface in self.ifaces

    def peer_of(self, address: str) -> Any:
        found = [p for w in self.ifaces.values() for p in w.peers.values() if p.address == address]
        return found[0] if found else None

    def names(self) -> tuple[IfName, ...]:
        return tuple(IfName(n) for n in sorted(self.ifaces))

    def heads(self) -> tuple[ConfHead, ...]:
        """Конфиги заведённых интерфейсов в каталоге AWG: занятые имя, порт и подсеть видны следующей подготовке."""
        return tuple(ConfHead(name=IfName(n), port=w.port, table_off=False, joining=False, addrs=(f"{w.prefix}.1/24",))
                     for n, w in sorted(self.ifaces.items()))

    # ── ответы ──────────────────────────────────────────────────────────────
    def awg_gen(self) -> AwgGen:
        """`host.awg_gen`: файла поколения нет — первое поколение без переезда."""
        return AwgGen(applied=self.applied, target=None, module_built="")

    def running(self) -> tuple[Job, ...]:
        """`job.running`: задания модели кончаются сразу — идущих нет."""
        return ()

    def define(self, iface: str, subnet_prefix: str, listen_port: int | None) -> Started:
        """`iface.define`: конфиг с ключами, юнит поднят; порт не назван — его выбирает служба хоста."""
        assert iface not in self.ifaces, f"интерфейс {iface} уже заведён"
        job = JobId(f"{len(self.jobs) + 1:016x}")
        self.jobs[job] = "ifdefine"
        self.made[job] = iface
        # ключ — заглушка формы ключа (base64 от 32 байт), своя у каждого интерфейса, не секрет
        pub = base64.b64encode(bytes([10 + len(self.ifaces)]) * 32).decode()
        self.ifaces[iface] = Window(prefix=subnet_prefix, port=FREE_PORT if listen_port is None else int(listen_port),
                                    pub=pub)
        return Started(job=job)

    def define_result(self, job: str) -> Defined:
        assert job in self.made, f"задания {job} подъёма интерфейса модель хоста не ставила"
        return Defined(created=True, port=Port(self.ifaces[self.made[job]].port))

    def iface_state(self, iface: str) -> UnitState:
        """`unit.iface_state`: юнит заведённого интерфейса включён и активен."""
        assert iface in self.ifaces, iface
        return UnitState(active="active", file_state="enabled", result="success")

    def params(self, iface: str) -> Params:
        w = self.ifaces[iface]
        return Params(pub=WgKey(w.pub), port=Port(w.port), opts=())

    def addrs(self, iface: str) -> tuple[str, ...]:
        return (f"{self.ifaces[iface].prefix}.1/24",)

    def live_addrs(self, iface: str) -> tuple[IfAddr4, ...]:
        return (IfAddr4(f"{self.ifaces[iface].prefix}.1/24"),)

    def allowed(self, iface: str) -> tuple[str, ...]:
        return tuple(f"{p.address}/32" for p in self.ifaces[iface].peers.values())

    def handshake(self, iface: str) -> Handshake:
        seen = [p.handshake for p in self.ifaces[iface].peers.values() if p.handshake is not None]
        return Handshake(present=True, at=max(seen) if seen else None)

    def show(self, iface: str) -> tuple[PeerState, ...]:
        return tuple(PeerState(pub=WgKey(pub), endpoint=None, allowed=(Net4(f"{p.address}/32"),),
                               handshake=p.handshake, rx=Bytes(p.rx), tx=Bytes(p.tx), keepalive=None)
                     for pub, p in self.ifaces[iface].peers.items())


# операции службы хоста, на которые отвечает только эта модель (имя «модуль.операция» → метод)
IFACES_ANSWERS: dict[str, str] = {
    "host.awg_gen": "awg_gen", "job.running": "running", "iface.define": "define",
    "iface.define_result": "define_result", "unit.iface_state": "iface_state",
}


__all__ = ["FREE_PORT", "IFACES_ANSWERS", "IfacesHost", "Window"]
