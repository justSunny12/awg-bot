"""rows.py — строки одной таблицы 5.0.0: то, что отдают правила и кладёт `move.db`."""
from __future__ import annotations

from typing import Iterable, NamedTuple

Value = int | float | str | bytes | None


class Rows(NamedTuple):
    """Колонки, которых здесь нет, получают умолчание схемы. Порядок строк — порядок записи. `last` — последний номер,
    который эта таблица выдавала у 4.2.0: номер удалённой последней строки второй раз не выдаётся. `over` — строка ложится поверх той, что завела схема."""
    table: str
    columns: tuple[str, ...]
    values: Iterable[tuple[Value, ...]]
    last: int = 0
    over: bool = False

    def __repr__(self) -> str:
        return f"Rows({self.table}: {', '.join(self.columns)})"    # в самих строках — закрытые ключи
