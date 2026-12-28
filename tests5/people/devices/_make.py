"""Догадки о сборке модуля devices и подставной конфиг пиров — в одном месте.

Что взято из договора: `devices/api.py` — порты `Peering` (пир на хосте), `Lifecycle` (перечень исполнений
`Bind[tuple[Lifecycle, ...]]` в порядке слоёв), `Relocation` (окно переезда), `Reserved` (адреса, которым
доверяют шлюзы); нужды от нижних — `users`, `identity`, `access`; исполнения портов нижних
у себя (`devices/serves.py`): `access.Owners` — `Owners(devices_api)` (так в шапке `access/build.py`),
`identity.Completes` назначения `holder` — `Handovers`, `users.Dependents` — снятие держателя.

Догадки (правятся здесь на стыке):
- `devices/build.py::build(base, *, access, identity, users, peering, lifecycle, relocation, reserved, blocking)`;
  места портов — `Bind`;
- `devices/serves.py`: `Owners(devices_api)`, `Handovers(devices_api)`, `Dependents(devices_api)` (имя
  исполнения `users.Dependents`), конструкторы берут исполнителя `Api` модуля;
- порт `Reserved` — вызываемый (`__call__`): на стенде — `fake_call`.

Нужда `users` даётся модулю через `Breakable` (`tests5/people/people/_make.py`): настоящий модуль как есть, а
тест может заставить один его шаг отказать (`w.ports["devices.users"].broken.add("limit_raise")`).

`Wires` — подставной конфиг интерфейсов за портом `Peering`: что поставлено, то и «занято»; пир, которого
сервер не заводил, тест кладёт `foreign(...)` (так его видит `Peering.occupied`).
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from awgbot.agent.devices import needs as devices_needs
from awgbot.agent.devices.model import Lane, Relocating
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import IfName
from tests5.kit import fake
from tests5.kit.neighbour import fake_call

from ..users._make import PSK

MAIN = IfName("awg0")
NEXT = IfName("awg1")
PREFIX = {MAIN: "192.0.2", NEXT: "198.51.100"}


class Hold:
    """Придержанный вызов хоста: первый вызов входит (`entered`) и ждёт `go`; дальнейшие идут сразу."""

    def __init__(self) -> None:
        self.entered, self.go = threading.Event(), threading.Event()
        self.used = False

    def wrap(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def held(*a: Any, **kw: Any) -> Any:
            if not self.used:
                self.used = True
                self.entered.set()
                assert self.go.wait(10), "придержанный вызов не отпущен"
            return real(*a, **kw)
        return held


class Wires:
    """Пиры конфигов интерфейсов, как их видит порт `Peering`: `iface → {открытый ключ: адрес}`."""

    def __init__(self) -> None:
        self.peers: dict[str, dict[str, str]] = {MAIN: {}, NEXT: {}}
        self.lanes: list[Lane] = [Lane(name=MAIN)]
        self.prefixes: dict[str, str] = dict(PREFIX)          # подсеть интерфейса со слов службы хоста
        self.port = fake(devices_needs.Peering, "Peering")
        self.port.answer_with("lanes", lambda: list(self.lanes))
        self.port.answer_with("prefix", lambda iface: self.prefixes[iface])
        self.port.answer_with("psk", lambda iface: PSK)
        self.port.answer_with("occupied", self._occupied)
        self.port.answer_with("put", self._put)
        self.port.answer_with("drop", self._drop)

    def _occupied(self, iface: str) -> list[str]:
        return sorted(self.peers[iface].values())

    def hold(self, op: str) -> Hold:
        """Придержать вызов `op` (`put`, `drop`, `occupied`): первый ждёт, пока тест не отпустит."""
        gate = Hold()
        real: dict[str, Callable[..., Any]] = {"put": self._put, "drop": self._drop, "occupied": self._occupied}
        self.port.reset(op).answer_with(op, gate.wrap(real[op]))
        return gate

    def _put(self, iface: str, pub: str, psk: str, address: str) -> bool:
        if pub in self.peers[iface]:
            return False
        self.peers[iface][pub] = address
        return True

    def _drop(self, iface: str, pub: str) -> bool:
        return self.peers[iface].pop(pub, None) is not None

    def foreign(self, pub: str, address: str, iface: str = MAIN) -> None:
        """Пир, которого сервер не заводил: стоит в конфиге, в базе его нет."""
        self.peers[iface][pub] = address

    def window(self) -> None:
        """Окно переезда: второй интерфейс среди `lanes`."""
        self.lanes = [Lane(name=MAIN), Lane(name=NEXT)]

    def addresses(self, iface: str = MAIN) -> set[str]:
        return set(self.peers[iface].values())

    def refuse(self, op: str) -> HostRefused:
        """Отказ службы хоста, как его поднимает порт `Peering`; дальше этот вызов отказывает."""
        err = HostRefused(HostRefusal(op=f"peers.{op}", code="failed", why="exit", detail="DUMMY"))
        self.port.reset(op).raises(op, err)
        return err

    def heal(self, op: str) -> None:
        self.port.reset(op).answer_with(op, self._put if op == "put" else self._drop)


class Window:
    """Окно переезда за портом `Relocation`: закрыто, пока тест его не откроет."""

    def __init__(self) -> None:
        self.state = Relocating(open=False, show_new=False, restart_pending=False)
        self.port = fake(devices_needs.Relocation, "Relocation")
        self.port.answer_with("state", lambda: self.state)
        self.devices: Any = None
        self.port.answer_with("twin", lambda device: self.devices.twin_add(device, NEXT))   # как зовёт переезд

    def open(self, *, show_new: bool = False) -> None:
        self.state = Relocating(open=True, show_new=show_new, restart_pending=False)

    def restart_pending(self) -> None:
        self.state = Relocating(open=False, show_new=True, restart_pending=True)


def ports(stack: Any) -> tuple[Wires, Window, Any]:
    """Порты `devices` стенда: заданные тестом (`wires=`, `window=`, `reserved=`) или по умолчанию."""
    wires = stack.ports.setdefault("wires", Wires())
    window = stack.ports.setdefault("window", Window())
    reserved = stack.ports.get("reserved")
    if reserved is None:
        reserved = fake_call(devices_needs.Reserved, "Reserved")
        reserved.answer(set())
        stack.ports["reserved"] = reserved
    return wires, window, reserved


def build_devices(stack: Any) -> Any:
    """Догадка: подпись сборки `devices`."""
    from awgbot.agent.devices import build as devices_build
    from tests5.people.people._make import Breakable
    wires, window, reserved = ports(stack)
    users = stack.ports.setdefault("devices.users", Breakable(stack.users))
    return devices_build.build(stack.base("devices"), access=stack.access, identity=stack.identity, users=users,
                               peering=_bound(stack, "devices.peering", wires.port),
                               lifecycle=stack.bind("devices.lifecycle"),
                               relocation=_bound(stack, "devices.relocation", window.port),
                               reserved=_bound(stack, "devices.reserved", reserved),
                               blocking=_bound(stack, "devices.blocking", _Blocking(stack)))


class _Blocking:
    """Порт `Blocking`: блокировки в стеке — их исполнение (они собираются позже — берутся при вызове), нет их —
    подставной «не закрыто»."""

    def __init__(self, stack: Any) -> None:
        self._stack = stack
        self._alone = stack.ports.setdefault("blocking", fake(devices_needs.Blocking, "Blocking"))
        self._alone.answer("by_admin", None).answer("lift_own", None).answer("lift_all", None)

    def _port(self) -> Any:
        if "blocks" not in getattr(self._stack, "names", ()):
            return self._alone
        from awgbot.agent.blocks import serves as blocks_serves
        return blocks_serves.Blocking(self._stack.blocks)

    def by_admin(self, device: Any) -> Any:
        return self._port().by_admin(device)

    def lift_own(self, device: Any) -> None:
        self._port().lift_own(device)

    def lift_all(self, device: Any) -> None:
        self._port().lift_all(device)


def _bound(stack: Any, name: str, impl: Any) -> Any:
    place = stack.bind(name)
    place.put(impl)
    return place


def seal_devices(stack: Any, dependents: list[Any]) -> None:
    """Исполнения портов нижних у `devices` (догадки имён `devices/serves.py`)."""
    from awgbot.agent.devices import serves as devices_serves
    stack.ports["window"].devices = stack.devices
    stack.binds["access.owners"].put(devices_serves.Owners(stack.devices))
    stack.binds["identity.completes.holder"].put(devices_serves.Handovers(stack.devices))
    dependents.append(devices_serves.Dependents(stack.devices))


def seal_lifecycle(stack: Any) -> None:
    """Перечень исполнений `devices.Lifecycle`: модули стека выше `devices`, затем подставные теста."""
    own: list[Any] = []
    if "blocks" in stack.names:
        from tests5.people.blocks import _make as blocks_make
        own.append(blocks_make.blocks_lifecycle(stack))
    stack.binds["devices.lifecycle"].put(tuple(own) + stack.extra_lifecycle)


def lifecycle_journal(names: tuple[str, ...] = ("blocks", "traffic", "slots", "routing")) -> tuple[Any, list[Any]]:
    """Подставные исполнения `devices.Lifecycle` в порядке слоёв и их общий журнал."""
    from ..users._make import Journal
    j = Journal()
    methods = ("device_born", "device_moved", "device_leaving", "slot_left")
    return j, [j.port(devices_needs.Lifecycle, f"{n}.Lifecycle", methods) for n in names]


__all__ = ["Hold", "MAIN", "NEXT", "PREFIX", "Window", "Wires", "build_devices", "lifecycle_journal", "ports", "seal_devices",
           "seal_lifecycle"]
