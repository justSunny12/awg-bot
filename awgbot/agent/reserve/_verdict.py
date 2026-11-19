"""_verdict.py — вердикт запасного слота выбора (порт `routing.Spare.verdict`): замер не чаще своего срока, между
замерами — последний вердикт; уступка запасного (`routing.Spare.yields`).

Общее двух исполнителей порта: слот «шлюзы второго сервера» у сервера (`rfpeer`) и запасной «шлюзы резерва» у
гостевого экземпляра (`zone`). Замер — зонд наружу через таблицу запасного (`routing.probe_via`); несущий трафик
меряется путём пользователей (без метки) по сроку зондов активного, вне его — коротким замером по метке своей таблицы
по редкому сроку. Оба срока — со сдвигом: строго периодический зонд наружу выглядит маячком. Срок 0 — мерить каждый
вызов. Вердикты несущего трафик и ждущего хранятся порознь: смена роли слота не подсовывает чужой вердикт.
"""
from __future__ import annotations

import threading
from typing import Callable, Final, Protocol

from awgbot.agent.reserve.rfpeer.model import RF_PEER_ID
from awgbot.agent.reserve.zone.model import RF_SPARE_ID
from awgbot.agent.routing.model import Mark, Verdict
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import IfName, Seconds

Probe = Callable[[IfName, Mark | None, bool], Verdict]     # `routing.probe_via(link, mark, standby)`
SPARES: Final = frozenset((RF_PEER_ID, RF_SPARE_ID))


def yields(active: SlotId | None, stable: list[SlotId]) -> bool:
    """Запасной не липкий: несёт трафик, а слот шлюза набрал серию «стабильно жив» — уступить."""
    return active in SPARES and any(s not in SPARES for s in stable)


class IdleProbe(Protocol):
    """Срок замера слота, несущего трафик, когда через него никто не ходит (`app.routing.probe_seconds` ×
    `probe_idle_multiplier`; 0 — мерить каждый вызов). Операции у `routing` нет (в `routing.Monitor` есть период
    замера, но не множитель простоя)."""

    def idle_probe(self) -> Seconds: ...


class Verdicts:
    """Кэш вердикта одного запасного слота. `every(active)` — срок замера в секундах для несущего трафик (`True`) и
    ждущего (`False`); `jitter` — доля сдвига срока (± от него); `rnd()` — число из `[0, 1)`."""

    def __init__(self, probe: Probe, every: Callable[[bool], float], *, jitter: float,
                 monotonic: Callable[[], float], rnd: Callable[[], float]) -> None:
        self._probe: Final = probe
        self._every: Final = every
        self._jitter: Final = jitter
        self._monotonic: Final = monotonic
        self._rnd: Final = rnd
        self._lock: Final = threading.Lock()
        self._last: dict[bool, Verdict] = {}
        self._next: dict[bool, float] = {}

    def clear(self) -> None:
        """Слот появился заново: прежний вердикт не в счёт."""
        with self._lock:
            self._last.clear()
            self._next.clear()

    def get(self, link: IfName, mark: Mark, active: bool) -> Verdict:
        now = self._monotonic()
        with self._lock:
            if active in self._last and now < self._next.get(active, 0.0):
                return self._last[active]
        verdict = self._probe(link, None if active else mark, not active)    # зонд — вне замка
        every = float(self._every(active))
        with self._lock:
            self._last[active] = verdict
            self._next[active] = now + every * (1.0 - self._jitter + 2.0 * self._jitter * self._rnd()) \
                if every > 0 else 0.0
        return verdict


__all__ = ["IdleProbe", "Probe", "SPARES", "Verdicts", "yields"]
