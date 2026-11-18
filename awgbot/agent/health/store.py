"""store.py — хранилище модуля health: ключи состояния `st_health` через шов ядра.

- загрузка, о которой уже сказано, — идентификатор строкой;
- последний замер ресурсов — JSON формы `calc.encode`;
- серии тревог ресурса — числа строкой и «1» / «0» взведённой тревоги (вид прежний: так их кладёт и
  перенос данных прежнего выпуска).

Всё это — счётчики, а не данные пользователей: коммит с ними отмечается счётчиком, то же значение
не пишется вовсе. Пишущий вызывает запись внутри своей транзакции (`tx`), читающий — под снимком.
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.health.model import Resource
from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.health"
MODULE: Final = "health"
BOOT: Final = "host_boot_id"
METRICS: Final = "host_metrics"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _put(self, key: str, value: str, *, counters: bool = True) -> None:
        # отметка счётчиков — после записи: всё записанное до неё в этой транзакции — счётчики
        if self._state.put(key, value, skip_same=True) and counters:
            self._kernel.note(COUNTERS)

    # ── загрузка ─────────────────────────────────────────────────────────────

    def boot(self) -> str:
        return self._state.get(BOOT) or ""

    def boot_put(self, boot_id: str) -> None:
        self._put(BOOT, boot_id)

    # ── замер ────────────────────────────────────────────────────────────────

    def metrics(self) -> str:
        return self._state.get(METRICS) or ""

    def metrics_put(self, raw: str) -> None:
        self._put(METRICS, raw)

    # ── серии тревог ресурса ─────────────────────────────────────────────────
    # Ключи названы прямо в обращениях к шву, а не параметром помощника: так их видит сторож реестра.

    def streak(self, resource: Resource) -> tuple[int, int, bool]:
        """(превышений подряд, нормы подряд, тревога взведена)."""
        return (_count(self._state.get(f"res_hi_{resource}")), _count(self._state.get(f"res_lo_{resource}")),
                self._state.get(f"res_alert_{resource}") == "1")

    def streak_put(self, resource: Resource, hi: int, lo: int) -> None:
        self._put(f"res_hi_{resource}", str(hi))
        self._put(f"res_lo_{resource}", str(lo))

    def armed_put(self, resource: Resource, armed: bool) -> None:
        """Отметка взведённой тревоги — в транзакции подтверждения доставки: вид той транзакции решает
        очередь, отметку счётчика здесь не ставим."""
        self._put(f"res_alert_{resource}", "1" if armed else "0", counters=False)


def _count(raw: str | None) -> int:
    try:
        return max(0, int(raw or 0))
    except ValueError:
        return 0


__all__ = ["Store", "table_of"]
