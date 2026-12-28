"""store.py — хранилище модуля health: ключи состояния `st_health` через шов ядра.

- загрузка, о которой уже сказано, — идентификатор строкой;
- последний замер ресурсов — JSON формы `calc.encode`;
- серии тревог ресурса — числа строкой и «1» / «0» взведённой тревоги (вид прежний: так их кладёт и
  перенос данных прежнего выпуска);
- замечания при запуске: сказанные последними и заглушённые человеком — ключи JSON-списком.

Всё это — счётчики, а не данные пользователей: коммит с ними отмечается счётчиком, то же значение
не пишется вовсе. Пишущий вызывает запись внутри своей транзакции (`tx`), читающий — под снимком.
"""
from __future__ import annotations

import json
from typing import ContextManager, Final

from awgbot.agent.health.model import Resource
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.health"
MODULE: Final = "health"
BOOT: Final = "host_boot_id"
METRICS: Final = "host_metrics"
REMARKS_TOLD: Final = "remarks_told"
REMARKS_MUTED: Final = "remarks_muted"


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _put(self, key: str, value: str) -> None:
        self._state.put(key, value, skip_same=True)          # вид записи — по ключу (шов)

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

    # ── замечания при запуске ────────────────────────────────────────────────

    def remarks_told(self) -> frozenset[str]:
        return _keys(self._state.get(REMARKS_TOLD))

    def remarks_told_put(self, keys: frozenset[str]) -> None:
        self._put(REMARKS_TOLD, json.dumps(sorted(keys), ensure_ascii=False))

    def remarks_muted(self) -> frozenset[str]:
        return _keys(self._state.get(REMARKS_MUTED))

    def remarks_muted_put(self, keys: frozenset[str]) -> None:
        self._put(REMARKS_MUTED, json.dumps(sorted(keys), ensure_ascii=False))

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
        """Отметка взведённой тревоги — в транзакции подтверждения доставки: вид той транзакции — по её
        остальным записям."""
        self._put(f"res_alert_{resource}", "1" if armed else "0")


def _keys(raw: str | None) -> frozenset[str]:
    """Нечитаемое — пусто: замечание скажется лишний раз, а не пропадёт."""
    try:
        got = json.loads(raw or "[]")
    except ValueError:
        return frozenset()
    return frozenset(k for k in got if isinstance(k, str)) if isinstance(got, list) else frozenset()


def _count(raw: str | None) -> int:
    try:
        return max(0, int(raw or 0))
    except ValueError:
        return 0


__all__ = ["Store"]
