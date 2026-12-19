"""base.py — общее у правил: таблица, чьи строки 5.0.0 хранит так же, и число из строки."""
from __future__ import annotations

from ..catalog.tables import COLUMNS
from ..errors import MoveError
from ..move.rows import Rows
from ..source.db import Base, Row


def same(base: Base, table: str, *, without: tuple[str, ...] = ()) -> Rows:
    """Таблица целиком, кроме названных колонок; вместе со счётчиком её номеров."""
    columns = tuple(c for c in COLUMNS[table] if c not in without)
    return Rows(table, columns, (tuple(row.values()) for row in base.rows(table, columns)), base.sequences().get(table, 0))


def number(table: str, row: Row, column: str) -> int:
    """Целое из колонки; в SQLite там может лежать что угодно — не целое не перевести, и это отказ."""
    value = row[column]
    if not isinstance(value, int):
        raise MoveError(f"{table}.{column}", "value")
    return value
