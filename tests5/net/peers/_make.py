"""Как тесты поднимают модуль `peers` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `peers/build.py::build(base, …) -> Built[Api]`; нужды — `devices.Api` (`wire`, `secret`,
`quarantine`, `iface_promoted`); порт у себя — `Window` (переезд); служба хоста —
операции `iface.*`, `unit.iface_state`, `job.wait`; долгая задача `peers.watch`, такт `peers.alive`, шаг
старта `peers.sweep`; интерфейс окна — строка `peer_iface`, основной — настройкой `app.awg.interface`.

Догадки (на стыке правится только этот файл):
- `peers.build.build(base, *, host, devices, window)` (докстрока `build.py`); место порта — `Bind`;
- сторона хоста — `peers._host.core.Core(host_client)`;
- сверка узнаёт файл интерфейса через `iface.conf_peers` / `iface.allowed`, модель — через `iface.addrs`,
  `iface.params`, общий ключ — `iface.psk`, ядро — `iface.show` / `iface.names`; подставная служба хоста
  (`Scene`) отвечает на всё это из одного состояния, поэтому тесты не зависят от того, каким из чтений
  тело пользуется;
- подставная служба хоста держит правило модели: адрес пира — ровно один `/32` из сетей адресов интерфейса,
  иначе `invalid{path: peer|back, why: ips}` на всю пачку (`iface.peer_put`, `iface.rebuild`), как у самой службы;
  отказы — через общий перевод ядра (`kernel.host.refusal`), как их видит модуль в работе;
- долгая задача — `Built.tasks` с именем `peers.watch`; её `run(stop)` исполняется в потоке теста и кончается,
  когда сценарий `conf_wait` ставит `stop`;
- «перезапуск процесса» — повторная сборка над той же базой.
"""
from __future__ import annotations

import base64
import ipaddress
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Secret, Wire
from awgbot.agent.kernel.host import HostRefused, refusal
from awgbot.agent.peers import needs as peers_needs
from awgbot.core.iface.model import ConfChange, ConfHead, ConfPeer, Handshake, Opt, Params, Peer, PeerState
from awgbot.core.unit.model import UnitState
from awgbot.proto.errors import HostRefusal, RemoteError
from tests5.kit import FakeClock, FakeHost, Stand, bound, fake, stand

MAIN = "awg0"
MOVING = "awg1"
PROBE_ADDR = "169.254.88.1/26"           # второй адрес интерфейса (link-local)


def key(n: int) -> str:
    """Ключ по форме WireGuard (base64 от 32 байт) — заглушка, собранная в коде."""
    return base64.b64encode(bytes([n % 256]) * 32).decode()


SERVER_PUB = key(0x01)
SERVER_PSK = key(0xAB)


@dataclass
class Box:
    """Интерфейс сервера глазами службы хоста: модель (адреса, порт, пиры) и то, что сейчас в файле и в ядре."""
    name: str
    addrs: tuple[str, ...]
    port: int | None = 51820
    file: dict[str, tuple[str, ...]] = field(default_factory=dict)      # ключ пира → строки `AllowedIPs`
    kernel: set[str] = field(default_factory=set)
    up: bool = True
    unreadable: bool = False
    enabled: bool = True


def refused(op: str, code: str, why: str = "", *, detail: str = "", path: str = "") -> HostRefused:
    """Отказ службы хоста в той форме, что видит модуль в работе: отказ провода через общий перевод ядра (он,
    например, хранит `path` только у `failed`) — не рукописный `HostRefusal`, который прятал бы расхождение."""
    data = {"why": why, "detail": detail}
    if path:
        data["path"] = path
    return HostRefused(refusal(op, RemoteError(code, dict(data))))


def peer_line(address: str) -> tuple[str, ...]:
    return (f"{address}/32",)


class Scene:
    """Подставная служба хоста интерфейсов сервера: отвечает из своего состояния, пишет общий журнал."""

    def __init__(self, host: FakeHost, *boxes: Box) -> None:
        self.host = host
        self.boxes = {b.name: b for b in boxes}
        self.journal: list[tuple[str, dict[str, Any]]] = []         # (операция, аргументы) хоста и соседей
        self.fail: dict[str, HostRefusal] = {}                      # операция хоста → отказ
        self.waits: list[Callable[..., ConfChange]] = []           # сценарий `conf_wait` по вызовам
        self.bad: set[str] = set()                                  # ключи, чей пир служба хоста отвергает
        for op, fn in {
            "iface.names": lambda: tuple(n for n, b in self.boxes.items() if b.up),
            "iface.params": lambda iface, stage="live": Params(pub=SERVER_PUB, port=self._read(iface).port,
                                                               opts=(Opt("Jc", "4"), Opt("H1", "1"))),
            "iface.addrs": lambda iface: self._read(iface).addrs,
            "iface.handshake": lambda iface: Handshake(present=self._box(iface).up, at=None),
            "iface.live_addrs": lambda iface: self._box(iface).addrs if self._box(iface).up else (),
            "iface.psk": lambda: SERVER_PSK,
            "iface.heads": lambda: tuple(ConfHead(name=b.name, port=b.port, table_off=False, joining=False,
                                                  addrs=self._read(b.name).addrs) for b in self.boxes.values()),
            "iface.conf_peers": self._conf_peers,
            "iface.allowed": self._allowed,
            "iface.show": self._show,
            "iface.rebuild": self._rebuild,
            "iface.peer_put": self._peer_put,
            "iface.peer_del": self._peer_del,
            "iface.conf_wait": self._conf_wait,
            "unit.iface_state": lambda iface: UnitState(active="active" if self._box(iface).up else "inactive",
                                                        file_state="enabled" if self._box(iface).enabled
                                                        else "disabled", result="success"),
        }.items():
            host.answer_with(op, self._logged(op, fn))

    # ── состояние ────────────────────────────────────────────────────────────
    def _box(self, iface: str) -> Box:
        found = self.boxes.get(iface)
        if found is None:
            raise refused("iface", "invalid", "unknown", path="iface")
        return found

    def _read(self, iface: str) -> Box:
        """Интерфейс, чей конфиг (и модель из него) читается; нечитаемый — отказ `failed{why: read, path}`."""
        box = self._box(iface)
        if box.unreadable:
            raise refused("iface", "failed", "read", detail="EACCES", path=f"/etc/amnezia/amneziawg/{iface}.conf")
        return box

    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            refusal = self.fail.get(op)
            if refusal is not None:
                raise HostRefused(refusal)
            return fn(**args)
        return run

    def refuse(self, op: str, code: str = "failed", why: str = "read") -> None:
        self.fail[op] = refused(op, code, why, detail="DUMMY").refusal

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    def ops(self, prefix: str = "") -> list[str]:
        return [op for op, _ in self.journal if op.startswith(prefix)]

    def calls(self, op: str) -> list[dict[str, Any]]:
        return [a for o, a in self.journal if o == op]

    def writes(self) -> list[str]:
        """Записи интерфейсов по порядку: возврат, постановка и снятие пиров."""
        return [op for op, _ in self.journal if op in ("iface.rebuild", "iface.peer_put", "iface.peer_del",
                                                         "devices.quarantine")]

    # ── чтения файла и ядра ──────────────────────────────────────────────────
    def _conf_peers(self, iface: str) -> tuple[ConfPeer, ...]:
        box = self._read(iface)
        return tuple(ConfPeer(pub=pub, ips=tuple(s for s in lines if "/" in s), allowed=(", ".join(lines),))
                     for pub, lines in box.file.items())

    def _allowed(self, iface: str) -> tuple[str, ...]:
        box = self._read(iface)
        return tuple(", ".join(lines) for lines in box.file.values())

    def _show(self, iface: str) -> tuple[PeerState, ...]:
        box = self._box(iface)
        if not box.up:
            raise refused("iface.show", "failed", "exit")
        return tuple(PeerState(pub=pub, endpoint=None, allowed=tuple(box.file.get(pub, ())), handshake=None, rx=0,
                               tx=0, keepalive=None) for pub in sorted(box.kernel))

    # ── записи ───────────────────────────────────────────────────────────────
    def _check(self, box: Box, op: str, peers: Sequence[Peer]) -> None:
        """Правило модели службы хоста: адрес пира — ровно один `/32` из сетей адресов интерфейса, иначе
        `invalid` и ничего не меняется (на всю пачку); `bad` — ключи, которые служба хоста отвергает так же."""
        nets = [ipaddress.IPv4Interface(a).network for a in box.addrs]
        for p in peers:
            ips = [ipaddress.ip_network(str(n), strict=False) for n in p.ips]
            fits = (len(ips) == 1 and ips[0].prefixlen == 32 and any(ips[0].network_address in n for n in nets)
                    and p.pub not in self.bad)
            if not fits:
                raise refused(op, "invalid", "ips", path="back" if op == "iface.rebuild" else "peer")

    def _rebuild(self, iface: str, back: tuple[Peer, ...]) -> bool:
        box = self._box(iface)
        self._check(box, "iface.rebuild", back)
        for p in back:
            box.file[p.pub] = tuple(p.ips)
            box.kernel.add(p.pub)
        return True

    def _peer_put(self, iface: str, peer: Peer) -> bool:
        box = self._box(iface)
        self._check(box, "iface.peer_put", (peer,))
        had = peer.pub in box.file and peer.pub in box.kernel
        box.file[peer.pub] = tuple(peer.ips)
        box.kernel.add(peer.pub)
        return not had

    def _peer_del(self, iface: str, pub: str) -> bool:
        box = self._box(iface)
        had = pub in box.file
        box.file.pop(pub, None)
        box.kernel.discard(pub)
        return had

    def _conf_wait(self, iface: str, seen: str | None, seconds: int) -> ConfChange:
        if not self.waits:
            raise AssertionError("conf_wait: сценарий кончился, а долгая задача не остановилась")
        return self.waits.pop(0)(iface=iface, seen=seen, seconds=seconds)


@dataclass
class Dev:
    """Устройство базы: номер, имя, ключи, адрес, интерфейс."""
    id: int
    address: str
    iface: str = MAIN
    name: str = ""
    profile: int = 2

    @property
    def pub(self) -> str:
        return key(0x40 + self.id)

    @property
    def psk(self) -> str:
        return key(0x80 + self.id)

    def wire(self) -> Wire:
        return Wire(device=self.id, profile=self.profile, holder=None, name=self.name or f"dev{self.id}",
                    public_key=self.pub, address=self.address, iface=self.iface, gateway=False, twin_of=None,
                    main=self.iface == MAIN)

    def secret(self) -> Secret:
        return Secret(device=self.id, private_key=key(0xC0 + self.id), public_key=self.pub, preshared_key=self.psk,
                      address=self.address, iface=self.iface, profile=self.profile, gateway=False, holder=None)


class Ports:
    """Подставные соседи и порты peers одного стенда."""

    def __init__(self, scene: Scene, devices: list[Dev] | None = None) -> None:
        self.scene = scene
        self.devs = list(devices or [])
        self.devices = fake(devices_api.Api)
        self.devices.answer_with("wire", lambda: [d.wire() for d in self.devs])
        self.devices.answer_with("secret", self._secret)
        self.next_quarantine = 900
        self.devices.answer_with("quarantine", self._quarantine)
        self.devices.answer_with("iface_promoted", self._promoted)
        self.window = fake(peers_needs.Window)
        self.window.answer("restart_pending", False)

    def _secret(self, device: int) -> Secret:
        self.scene.journal.append(("devices.secret", {"device": device}))
        for d in self.devs:
            if d.id == device:
                return d.secret()
        raise AssertionError(f"secret: устройства {device} нет")

    def _promoted(self, old: str, new: str) -> int:
        self.scene.journal.append(("devices.iface_promoted", {"old": old, "new": new}))
        return 0

    def _quarantine(self, public_key: str, preshared_key: str, address: str, iface: str) -> int | None:
        self.scene.journal.append(("devices.quarantine", {"public_key": public_key, "preshared_key": preshared_key,
                                                          "address": address, "iface": iface}))
        if any(d.address == address for d in self.devs):
            return None
        self.next_quarantine += 1
        return self.next_quarantine


def main_box(**kw: Any) -> Box:
    return Box(name=MAIN, addrs=("10.8.1.1/24", PROBE_ADDR), **kw)


def moving_box(**kw: Any) -> Box:
    return Box(name=MOVING, addrs=("10.8.2.1/24",), port=51821, **kw)


def placed(box: Box, *devs: Dev) -> Box:
    """Пиры устройств на месте: в файле и в ядре."""
    for d in devs:
        box.file[d.pub] = peer_line(d.address)
        box.kernel.add(d.pub)
    return box


def _deps(ports: Ports) -> dict[str, Any]:
    from awgbot.agent.peers._host import core as peers_host
    return {"host": peers_host.Core(ports.scene.host), "devices": ports.devices,
            "window": bound(ports.window, "peers.window")}


def peers_stand(tmp_path: str | Path, *boxes: Box, devices: list[Dev] | None = None,
                settings: dict[str, object] | None = None, clock: FakeClock | None = None,
                role: str = "server") -> tuple[Stand, Ports]:
    """Модуль peers своей сборкой; служба хоста — `Scene` над интерфейсами `boxes` (по умолчанию — основной)."""
    from awgbot.agent.peers import build as peers_build
    scene = Scene(FakeHost(), *(boxes or (main_box(),)))
    ports = Ports(scene, devices)
    st = stand(peers_build.build, "peers", tmp_path, role=role, settings=settings, clock=clock,  # type: ignore[arg-type]
               **_deps(ports))
    return st, ports


def rebuild(st: Stand, ports: Ports) -> Any:
    """Перезапуск процесса глазами модуля: новая сборка над той же базой и той же службой хоста."""
    from awgbot.agent.peers import build as peers_build
    made = peers_build.build(st.base, **_deps(ports))
    return made[0] if isinstance(made, tuple) else made


def task(built: Any, name: str = "peers.watch") -> Any:
    found = [t for t in built.tasks if t.name == name]
    assert found, f"долгой задачи {name} нет (есть {[t.name for t in built.tasks]})"
    return found[0]


Answer = tuple[str, bool, bool] | Callable[[], ConfChange | tuple[str, bool, bool]]


def watch(st: Stand, ports: Ports, *answers: Answer, built: Any = None) -> threading.Event:
    """Прогнать долгую задачу `peers.watch` по сценарию `conf_wait`: ответы `(rev, foreign, known)` по порядку
    (или функция без аргументов, которая сначала меняет обстановку, а потом называет ответ), затем — тишина, на
    которой задача получает `stop`. Ответ — событие остановки (поставлено)."""
    stop = threading.Event()
    plan = list(answers)

    def nxt(iface: str, seen: str | None, seconds: int) -> ConfChange:
        if plan:
            step = plan.pop(0)
            said = step() if callable(step) else step
            if isinstance(said, ConfChange):
                return said
            rev, foreign, known = said
            return ConfChange(rev=rev, foreign=foreign, known=known)
        stop.set()
        return ConfChange(rev=seen or "DUMMY-rev-0", foreign=False, known=True)

    ports.scene.waits = [nxt] * (len(answers) + 8)
    task(built or st.built).run(stop)
    assert stop.is_set(), "долгая задача кончилась, не дождавшись остановки"
    return stop


__all__ = ["Box", "Dev", "MAIN", "MOVING", "PROBE_ADDR", "Ports", "SERVER_PSK", "SERVER_PUB", "Scene", "key",
           "main_box", "moving_box", "peer_line", "peers_stand", "placed", "rebuild", "refused", "task", "watch"]
