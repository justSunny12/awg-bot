"""spare.py — запасной слот «шлюзы резерва» в сборке гостевого экземпляра (`api.GuestSpare`).

Маршрутизацию в зоне ведёт тот же модуль `routing`, что на основе (слоты из реплики, их линки — стороны зоны).
Сверх них — запасной слот `RF_SPARE_ID` с линком `RF_SPARE_IF` (veth в зону; хост резерва направляет его трафик в
линк своего активного слота): только пока бот резерва его разрешает (`HostedState.rf_via`), в порядке кандидатов —
последний, не липкий — слот основы, набравший серию «стабильно жив», забирает трафик. Живость — зондом наружу через
таблицу запасного (рукопожатия у veth нет): несущий трафик — по сроку зондов активного, вне его — по редкому сроку,
оба со сдвигом; между замерами — последний вердикт.
"""
from __future__ import annotations

import ipaddress
import random
import threading
import time
from typing import Callable, Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.reserve.guest.ctl.model import HostedState
from awgbot.agent.reserve.rfpeer.model import RF_PEER_ID
from awgbot.agent.reserve.zone.model import RF_SPARE_ID, RF_SPARE_IF, SPARE_JITTER
from awgbot.agent.routing.model import PROBE_IDLE, PROBE_SECONDS, STANDBY_PROBE, Mark, NoBackupCode, PairHop, \
    PeerName, SpareRoute, Verdict
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Addr4, IfName

ProbeVia = Callable[[IfName, Mark | None, bool], Verdict]
Hosted = Callable[[], HostedState | None]
SPARES: Final = frozenset((RF_PEER_ID, RF_SPARE_ID))


class Verdicts:
    """Кэш вердикта запасного слота: замер — не чаще срока (несущий трафик и вне его — свои сроки), между — прежний."""

    def __init__(self, probe_via: ProbeVia, settings: Conf, *, monotonic: Callable[[], float],
                 rnd: Callable[[], float]) -> None:
        self._probe_via: Final = probe_via
        self._settings: Final = settings
        self._monotonic: Final = monotonic
        self._rnd: Final = rnd
        self._lock: Final = threading.Lock()
        self._last: dict[bool, Verdict] = {}
        self._next: dict[bool, float] = {}

    def clear(self) -> None:
        with self._lock:
            self._last.clear()
            self._next.clear()

    def _every(self, active: bool) -> float:
        if active:                                       # зонды активного, когда через линк никто не ходит
            return float(self._settings.get(PROBE_SECONDS)) * float(self._settings.get(PROBE_IDLE))
        return float(self._settings.get(STANDBY_PROBE)) * 60.0

    def get(self, link: IfName, mark: Mark, active: bool) -> Verdict:
        now = self._monotonic()
        with self._lock:
            if active in self._last and now < self._next.get(active, 0.0):
                return self._last[active]
        verdict = self._probe_via(link, None if active else mark, not active)
        every = self._every(active)
        with self._lock:
            self._last[active] = verdict
            self._next[active] = now + every * (1.0 - SPARE_JITTER + 2.0 * SPARE_JITTER * self._rnd()) if every > 0 \
                else 0.0
        return verdict


def yields(active: SlotId | None, stable: list[SlotId]) -> bool:
    """Запасной несёт трафик, а слот шлюза набрал серию «стабильно жив» — уступить."""
    return active in SPARES and any(s not in SPARES for s in stable)


def via_of(cidr: str) -> Addr4 | None:
    """Шлюз маршрута запасного — адрес хоста в /30 veth РФ-трафика (первый); /30 не разобрана — `None`, как у
    линка «точка-точка»."""
    try:
        return Addr4(str(next(iter(ipaddress.ip_network(cidr, strict=False).hosts()))))
    except (ValueError, StopIteration):
        return None


class GuestSpareBody:
    """Исполнение `api.GuestSpare`."""

    def __init__(self, hosted: Hosted, probe_via: ProbeVia, settings: Conf, *,
                 monotonic: Callable[[], float] = time.monotonic, rnd: Callable[[], float] = random.random) -> None:
        self._hosted: Final = hosted
        self._verdicts: Final = Verdicts(probe_via, settings, monotonic=monotonic, rnd=rnd)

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


__all__ = ["GuestSpareBody", "Hosted", "ProbeVia", "SPARES", "Verdicts", "via_of", "yields"]
