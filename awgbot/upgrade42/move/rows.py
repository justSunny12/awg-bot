"""rows.py — строки одной таблицы 5.0.0: то, что отдают правила и кладёт `move.db`."""
from __future__ import annotations

from typing import Iterable, NamedTuple

Value = int | float | str | bytes | None


class Rows(NamedTuple):
    """Колонки, которых здесь нет, получают умолчание схемы. Порядок строк — порядок записи."""
    table: str
    columns: tuple[str, ...]
    values: Iterable[tuple[Value, ...]]
