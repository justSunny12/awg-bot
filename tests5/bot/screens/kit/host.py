"""Модель хоста сервера для стенда экранов: состояние хоста и ответы службы хоста функциями над ним.

Мир стенда — состояние, а не порядок вызовов: агент спрашивает службу хоста сколько хочет и в каком хочет
порядке, ответ — из состояния на момент вызова. Операции, которые сценарии не зовут, не заданы: такой вызов —
`Unprogrammed` с именем операции (провал), а не выдуманный ответ.

Отвечаются только операции, которые зовут сценарии стенда; список растёт вместе со сценариями разделов.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Callable

from awgbot.core.host.model import Boot, BootId, CpuTicks, DiskUse, HostPath, Metrics
from awgbot.core.iface.model import Params, Peer, PeerState
from awgbot.core.fw.model import DropImage
from awgbot.proto.types import Addr4, Applied, Bytes, Moment, Net4, Seconds, WgKey, WgPriv
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal
from tests5.kit.host import FakeHost

IFACE = "awg0"                                 # интерфейс сервера эталонов (`config.AWG_INTERFACE` 4.2.0)
SUBNET = "10.8.1"                              # подсеть пользователей эталонов

# операции службы хоста, на которые модель отвечает (имя «модуль.операция» → метод модели)
ANSWERS: dict[str, str] = {
    "host.metrics": "metrics", "host.boot": "boot",
    "iface.params": "params", "iface.psk": "psk", "iface.show": "show", "iface.peer_put": "peer_put",
    "iface.peer_del": "peer_del",
    "iface.addrs": "addrs", "iface.allowed": "allowed",
    "fw.drop_put": "drop_put", "fw.drop_get": "drop_get", "fw.acct_get": "acct_get",
}


def _key(n: int) -> str:
    """Заглушка ключа WireGuard по номеру: форма ключа (base64 от 32 байт), значение — не секрет."""
    return base64.b64encode(bytes([n % 256]) * 32).decode()


@dataclass
class Live:
    """Пир интерфейса в ядре: адрес, счётчики и последнее рукопожатие (секунды эпохи; не было — нет)."""
    psk: str | None
    address: str
    rx: int = 0
    tx: int = 0
    handshake: int | None = None


@dataclass
class ServerHost:
    """Состояние хоста сервера: замер — тики процессора, память, носители (точка монтирования → всего, занято) и
    время с загрузки; интерфейс AWG — поднят ли он в ядре и его пиры; принятый список закрытых адресов."""
    cpu_busy: int = 70                          # тики процессора с загрузки: загрузку агент считает по двум замерам
    cpu_total: int = 1000
    cpu_step: tuple[int, int] = (0, 0)          # прирост тиков (занято, всего) на каждое чтение: агент без такта
                                                # мерит загрузку двумя чтениями подряд
    ram_total: int | None = 2 * 2 ** 30         # None — не прочиталось
    ram_available: int | None = 1536 * 2 ** 20
    disks: dict[str, tuple[int, int]] = field(default_factory=lambda: {"/": (40 * 2 ** 30, 8 * 2 ** 30)})
    uptime: int | None = 3 * 86400              # секунды с загрузки
    moment: Callable[[], str] | None = None     # часы мира строкой хранения: момент замера
    boot_id: str = "boot-1"                     # идентификатор загрузки ядра: другой — хост перезагружался
    boot_at: str | None = None                  # момент загрузки; не задан — момент первого вопроса (старт роли)
    up: bool = True                             # интерфейс AWG поднят в ядре
    peers: dict[str, Live] = field(default_factory=dict)   # открытый ключ → пир
    drop: tuple[str, ...] = ()
    drop_gen: int = 0

    def fake(self) -> FakeHost:
        """Подставная служба хоста, отвечающая из этого состояния."""
        host = FakeHost()
        for op, method in ANSWERS.items():
            host.answer_with(op, getattr(self, method))
        return host

    def peer_of(self, address: str) -> Live:
        """Пир по адресу в туннеле — миру: счётчики и рукопожатие устройства."""
        found = [p for p in self.peers.values() if p.address == address]
        assert found, f"пира с адресом {address} в модели хоста нет"
        return found[0]

    # ── ответы ──────────────────────────────────────────────────────────────
    def _disk(self, mount: str) -> DiskUse:
        total, used = self.disks[mount]
        return DiskUse(mount=HostPath(mount), total=Bytes(total), used=Bytes(used), avail=Bytes(total - used))

    def metrics(self) -> Metrics:
        """`host.metrics`: носители — корень первым; датчика температуры и платы со словом питания нет."""
        mounts = sorted(self.disks, key=lambda m: (m != "/", m))
        root = self._disk("/") if "/" in self.disks else None
        assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
        ticks = CpuTicks(busy=self.cpu_busy, total=self.cpu_total)
        self.cpu_busy, self.cpu_total = self.cpu_busy + self.cpu_step[0], self.cpu_total + self.cpu_step[1]
        return Metrics(cpu=ticks,
                       ram_total=None if self.ram_total is None else Bytes(self.ram_total),
                       ram_available=None if self.ram_available is None else Bytes(self.ram_available),
                       root=root, data=root, disks=tuple(self._disk(m) for m in mounts),
                       uptime=None if self.uptime is None else Seconds(self.uptime), root_dev=None,
                       soc_temp_mc=None, board=False, at=Moment(self.moment()))

    def boot(self) -> Boot:
        """`host.boot`: загрузка хоста. Момент — один на загрузку: заданный или первый вопрос (шаг старта роли
        при часах `T0`), а не «сейчас» каждого вопроса — иначе загрузка ехала бы вместе с часами мира."""
        if self.boot_at is None:
            assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
            self.boot_at = self.moment()
        return Boot(id=BootId(self.boot_id), at=Moment(self.boot_at))

    def params(self, iface: str, stage: str = "live") -> Params:
        """`iface.params`: ключ и порт интерфейса сервера; параметров протокола в эталонах нет."""
        assert iface == IFACE, iface
        return Params(pub=WgKey(_key(1)), port=None, opts=())

    def psk(self) -> WgPriv:
        return WgPriv(_key(2))

    def addrs(self, iface: str) -> tuple[str, ...]:
        assert iface == IFACE, iface
        return (f"{SUBNET}.1/24",)

    def allowed(self, iface: str) -> tuple[str, ...]:
        assert iface == IFACE, iface
        return tuple(f"{p.address}/32" for p in self.peers.values())

    def show(self, iface: str) -> tuple[PeerState, ...]:
        """`iface.show`: пиры со слов ядра; интерфейс опущен — отказ, как у настоящей службы."""
        assert iface == IFACE, iface
        if not self.up:                         # интерфейса в ядре нет — `failed` без ключей
            raise HostRefused(HostRefusal(op="iface.show", code="failed", why="", detail="", path=""))
        return tuple(PeerState(pub=WgKey(pub), endpoint=None, allowed=(Net4(f"{p.address}/32"),),
                               handshake=p.handshake, rx=Bytes(p.rx), tx=Bytes(p.tx), keepalive=None)
                     for pub, p in self.peers.items())

    def peer_put(self, iface: str, peer: Peer) -> bool:
        assert iface == IFACE, iface
        if peer.pub in self.peers:
            return False
        (net,) = peer.ips
        self.peers[peer.pub] = Live(psk=peer.psk, address=net.split("/")[0])
        return True

    def peer_del(self, iface: str, pub: str) -> bool:
        """`iface.peer_del`: устройство снято — пира в ядре больше нет."""
        assert iface == IFACE, iface
        return self.peers.pop(pub, None) is not None

    def drop_put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        changed = tuple(addrs) != self.drop
        self.drop, self.drop_gen = tuple(addrs), max(gen, self.drop_gen)
        return Applied(changed=changed, gen=self.drop_gen)

    def drop_get(self) -> DropImage:
        return DropImage(gen=self.drop_gen, addrs=tuple(Addr4(a) for a in self.drop))

    def acct_get(self) -> None:
        """`fw.acct_get`: таблицы учёта нет — трафик через шлюзы эталонам главной не нужен."""
        return None


__all__ = ["ANSWERS", "IFACE", "Live", "SUBNET", "ServerHost"]
