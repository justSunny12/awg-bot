"""spare.py — запасной слот «шлюзы резерва» в сборке гостевого экземпляра (`api.GuestSpare`).

Маршрутизацию в зоне ведёт тот же модуль `routing`, что на основе (слоты из реплики, их линки — стороны зоны).
Сверх них — запасной слот `RF_SPARE_ID` с линком `RF_SPARE_IF` (veth в зону; хост резерва направляет его трафик в
линк своего активного слота): только пока бот резерва его разрешает (`HostedState.rf_via`), в порядке кандидатов —
последний, не липкий — слот основы, набравший серию «стабильно жив», забирает трафик. Живость — зондом наружу через
таблицу запасного (рукопожатия у veth нет), сроки и кэш вердикта — `reserve/_verdict.py`.
"""
from __future__ import annotations

import ipaddress
import random
from typing import Callable, Final

from awgbot.agent.reserve._verdict import IdleProbe, Verdicts, yields
from awgbot.agent.reserve.guest.ctl.model import HostedState
from awgbot.agent.reserve.zone.model import RF_SPARE_ID, RF_SPARE_IF, SPARE_JITTER
from awgbot.agent.reserve.zone.needs import SpareRouting
from awgbot.agent.routing.model import Mark, NoBackupCode, PairHop, PeerName, SpareRoute, Verdict
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Addr4, IfName

Hosted = Callable[[], HostedState | None]


def via_of(cidr: str) -> Addr4 | None:
    """Шлюз маршрута запасного — адрес хоста в /30 veth РФ-трафика (первый); /30 не разобрана — `None`, как у
    линка «точка-точка»."""
    try:
        return Addr4(str(next(iter(ipaddress.ip_network(cidr, strict=False).hosts()))))
    except (ValueError, StopIteration):
        return None


class GuestSpareBody:
    """Исполнение `api.GuestSpare`."""

    def __init__(self, hosted: Hosted, routing: SpareRouting, idle: IdleProbe, *, monotonic: Callable[[], float],
                 rnd: Callable[[], float] = random.random) -> None:
        self._hosted: Final = hosted
        self._routing: Final = routing
        self._idle: Final = idle
        self._verdicts: Final = Verdicts(routing.probe_via, self._every, jitter=SPARE_JITTER, monotonic=monotonic,
                                         rnd=rnd)

    def _every(self, active: bool) -> float:
        # несущий трафик — по сроку зондов активного, когда через линк никто не ходит; ждущий — редким сроком автомата
        return float(self._idle.monitor().idle_probe) if active else float(self._routing.monitor().standby_probe)

    def slots(self) -> list[SpareRoute]:
        st = self._hosted()
        if st is None or not st.rf_via:
            return []
        return [SpareRoute(SlotId(RF_SPARE_ID), IfName(RF_SPARE_IF), via_of(st.rf_cidr))]

    def verdict(self, slot: SlotId, active: bool) -> Verdict:
        return self._verdicts.get(IfName(RF_SPARE_IF), Mark(1 << RF_SPARE_ID), active)

    def yields(self, active: SlotId | None, stable: list[SlotId]) -> bool:
        return yields(active, stable)

    def absent(self) -> tuple[NoBackupCode, PeerName] | None:
        return None

    def pair(self) -> PairHop | None:
        return None


__all__ = ["GuestSpareBody", "Hosted", "via_of"]
