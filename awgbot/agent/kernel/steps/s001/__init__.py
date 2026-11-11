"""s001 — шаг 1: база 4.2 — в схему 5.0.

Одна транзакция с подъёмом номера схемы, без внешних ключей (перестройка
таблиц-родителей), части по порядку:
- `state` — состояние из общей таблицы по таблицам владельцев;
- `identity` — кто есть кто: участники, привязки, роли и коды из столбцов
  профилей, таблицы передачи устройств, строки пары и администратора установки;
- `rebuild` — таблицы без снятых столбцов и со столбцами в порядке свежей схемы.

Счёт каждой части — в общем итоге шага: строк было столько-то, каждая учтена.
"""
from __future__ import annotations

from typing import Final

from ...migrate import Counts, Ctx
from . import identity, rebuild, state
from .state import FORMER, JOURNAL, PLACED, RETIRED

TITLE: Final = "база 4.2 — в схему 5.0"
__all__ = ["FORMER", "JOURNAL", "PLACED", "RETIRED", "TITLE", "run"]


def run(con, ctx: Ctx) -> Counts:                       # type: ignore[no-untyped-def]
    counts: dict[str, object] = {}
    counts.update(state.run(con, ctx))
    moved = identity.run(con, ctx)
    counts.update(moved.counts)
    counts.update(rebuild.run(con, ctx, moved))
    identity.verify(con, ctx, moved)
    return counts                                       # type: ignore[return-value]
