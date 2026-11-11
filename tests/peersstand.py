"""Стенд модуля сверки пиров агента: настоящий `Peers` над подставными соседями.

Мир стенда задаётся данными: устройства базы (`wires`), пиры в конфигах
интерфейсов (`views`; интерфейс без вида — конфиг не прочитан), блокировки в
ядре (`present`, `counts`; `None` — ядро не ответило), что решает второй
сервер пары (`following`, `held`). Каждое обращение к соседу пишется в `calls`
по порядку — по ним видно, что и когда сверка сделала.

Ключи — заглушки DUMMY, адреса — из подсетей пользователей.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from awgbot.agent.devices.model import Removed, Wire
from awgbot.agent.peers.ops import Peers, Refused
from awgbot.proto.types import Addr4, IfName, WgKey

MAIN_IF = IfName("awg0")
MIGRATION_IF = IfName("awg1")
SERVICE_PROFILE = 2
THRESHOLD = 2


def wire(device: int, address: str, iface: IfName = MAIN_IF, *, profile: int = 50, blocked: bool = False,
         gateway: bool = False) -> Wire:
    return Wire(device=device, profile=profile, name=f"Устройство {device}", public_key=key(device),
                address=Addr4(address), iface=iface, blocked=blocked, gateway=gateway)


def key(n: int) -> WgKey:
    return WgKey(f"DUMMY-PUB-{n}")


@dataclass
class PeersStand:
    wires: list[Wire] = field(default_factory=list)
    views: dict[IfName, dict[WgKey, Addr4]] = field(default_factory=dict)
    names: list[IfName] = field(default_factory=lambda: [MAIN_IF])
    misses: dict[int, int] = field(default_factory=dict)
    holders: dict[int, int] = field(default_factory=dict)       # устройство → держатель
    psk_value: WgKey | None = WgKey("DUMMY-PSK")              # None — параметры не прочитаны
    busy: set[Addr4] = field(default_factory=set)               # адреса, которые карантин не примет
    present: set[Addr4] | None = field(default_factory=set)
    counts: dict[Addr4, int] | None = field(default_factory=dict)
    refuse: set[tuple[str, Addr4]] = field(default_factory=set)  # (close|open, адрес) — служба хоста отказала
    following: bool = False
    held: list[Addr4] | None = None
    calls: list[tuple[str, object]] = field(default_factory=list)
    _next: int = 100

    def peers(self) -> Peers:
        return Peers(devices=_Devices(self), misses=_Misses(self), following=_Following(self),
                     ifaces=_Ifaces(self), gate=_Gate(self), threshold=THRESHOLD)

    def did(self, name: str) -> list[object]:
        return [arg for n, arg in self.calls if n == name]


class _Devices:
    def __init__(self, s: PeersStand) -> None:
        self.s = s

    def wire(self) -> list[Wire]:
        self.s.calls.append(("wire", None))
        return list(self.s.wires)

    def lost(self, device: int) -> Removed:
        self.s.calls.append(("lost", device))
        w = next(w for w in self.s.wires if w.device == device)
        self.s.wires.remove(w)
        return Removed(device=device, name=w.name, profile=w.profile, holder=self.s.holders.get(device))

    def quarantine(self, public_key: WgKey, preshared_key: WgKey, address: Addr4, iface: IfName) -> int | None:
        self.s.calls.append(("quarantine", (public_key, preshared_key, address, iface)))
        if address in self.s.busy or any(w.address == address for w in self.s.wires):
            return None
        self.s._next += 1
        self.s.wires.append(Wire(device=self.s._next, profile=SERVICE_PROFILE, name=f"? {address}",
                                 public_key=public_key, address=address, iface=iface, blocked=False, gateway=False))
        return self.s._next


class _Misses:
    def __init__(self, s: PeersStand) -> None:
        self.s = s

    def bump(self, device: int) -> int:
        self.s.calls.append(("bump", device))
        self.s.misses[device] = self.s.misses.get(device, 0) + 1
        return self.s.misses[device]

    def reset(self, device: int) -> None:
        self.s.calls.append(("reset", device))
        self.s.misses[device] = 0


class _Following:
    def __init__(self, s: PeersStand) -> None:
        self.s = s

    def following(self) -> bool:
        self.s.calls.append(("following", None))
        return self.s.following

    def blocks(self) -> list[Addr4] | None:
        self.s.calls.append(("held", None))
        return None if self.s.held is None else list(self.s.held)


class _Ifaces:
    def __init__(self, s: PeersStand) -> None:
        self.s = s

    def names(self) -> list[IfName]:
        return list(self.s.names)

    def peers(self, iface: IfName) -> dict[WgKey, Addr4]:
        self.s.calls.append(("view", iface))
        if iface not in self.s.views:
            raise Refused(f"нет конфига {iface}")
        return dict(self.s.views[iface])

    def psk(self) -> WgKey:
        if self.s.psk_value is None:
            raise Refused("параметры не прочитаны")
        return self.s.psk_value


class _Gate:
    def __init__(self, s: PeersStand) -> None:
        self.s = s

    def blocked(self) -> set[Addr4]:
        if self.s.present is None:
            raise Refused("ядро не ответило")
        return set(self.s.present)

    def counts(self) -> dict[Addr4, int]:
        if self.s.counts is None:
            raise Refused("ядро не ответило")
        return dict(self.s.counts)

    def close(self, address: Addr4) -> None:
        self.s.calls.append(("close", address))
        if ("close", address) in self.s.refuse:
            raise Refused("не наложено")

    def open(self, address: Addr4) -> None:
        self.s.calls.append(("open", address))
        if ("open", address) in self.s.refuse:
            raise Refused("не снято")
