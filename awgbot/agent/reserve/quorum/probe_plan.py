"""probe_plan.py — подсети сервера, пересекающие блок зондов кворума (причины `overlap` выключенного кворума).

Источники — подсети пользователей интерфейсов сервера, сети гостевой зоны из настроек, пространство адресов локальных
сетей шлюзов. Источник, который не ответил, пропускается: пересечение, которого не узнать, кворум не выключает.
Зовётся из транзакции перехода: только чтения памяти соседей и настроек.
"""
from __future__ import annotations

import ipaddress
from typing import Callable, Final, Iterable

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve.model import ZONE_CIDR, ZONE_POOL, ZONE_RF_CIDR, ZONE_TG_CIDR
from awgbot.agent.slots import api as slots_api
from awgbot.agent.wire.quorum.addrs import PROBE_NET
from awgbot.proto.types import Net4

_ZONE: Final = (ZONE_POOL, ZONE_CIDR, ZONE_RF_CIDR, ZONE_TG_CIDR)


def _net(value: object) -> ipaddress.IPv4Network | None:
    # число `ip_network` приняло бы за адрес: сетью считается только строка
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        net = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        return None
    return net if isinstance(net, ipaddress.IPv4Network) else None


def _safe(read: Callable[[], Iterable[object]]) -> tuple[object, ...]:
    try:
        return tuple(read())
    except Exception:
        return ()


class Plan:
    """`lead_needs.Overlaps`: подсети, пересекающие блок зондов, в порядке источников, без повторов."""

    def __init__(self, peers: peers_api.Api, slots: slots_api.Api, settings: Conf) -> None:
        self._peers: Final = peers
        self._slots: Final = slots
        self._settings: Final = settings

    def _values(self) -> list[object]:
        out: list[object] = list(_safe(lambda: [i.subnet for i in self._peers.ifaces()]))
        for decl in _ZONE:
            out.extend(_safe(lambda: [self._settings.get(decl)]))
        out.extend(_safe(lambda: [self._slots.lan_space()]))
        return out

    def __call__(self) -> tuple[Net4, ...]:
        found: list[Net4] = []
        for value in self._values():
            net = _net(value)
            if net is None or not net.overlaps(PROBE_NET):
                continue
            text = Net4(str(net))
            if text not in found:
                found.append(text)
        return tuple(found)


__all__ = ["Plan"]
