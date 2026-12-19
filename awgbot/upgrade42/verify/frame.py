"""frame.py — общее у пунктов сверки: расхождение, прочитанное с обеих сторон и сравнение строк таблицы.

Ожидаемое считается здесь заново, по бумаге правил, а не кодом `rules`: ошибка правила, повторённая сверкой, прошла бы
незамеченной. Расхождение несёт номер пункта и имя; значений — никогда.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator, NamedTuple

from ..catalog.tables import COLUMNS
from ..moment import STORE_TZ
from ..site import Site
from ..source.db import Base, Row, Value

Line = tuple[Value, ...]


class Diff(NamedTuple):
    point: int
    what: str

    def __str__(self) -> str:
        return f"V-{self.point} {self.what}"


@dataclass
class Seen:
    """Обе стороны. `at` — момент переноса, каким его записала новая база; `checked` — таблицы 5.0.0, которые сверены:
    прочие обязаны быть пусты."""
    site: Site
    old: Base
    new: Base
    root: Path                                             # файлы выхода по их путям на хосте
    admin: int = 0
    at: str = ""
    checked: set[str] = field(default_factory=set)

    def was(self, table: str, *columns: str) -> list[Row]:
        return list(self.old.rows(table, columns or COLUMNS[table]))

    def now(self, table: str, *columns: str) -> list[Row]:
        self.checked.add(table)
        return list(self.new.rows(table, columns))

    def slots(self) -> set[int]:
        return {g["id"] for g in self.was("gateways", "id") if isinstance(g["id"], int)}


def as_moment(value: object) -> datetime:
    """Момент из строки; без пояса — в поясе хранения. Не момент — `ValueError`."""
    at = datetime.fromisoformat(str(value))
    return (at if at.tzinfo else at.replace(tzinfo=STORE_TZ)).replace(microsecond=0)


def is_stored(value: object) -> bool:
    """Записан ли момент так, как его хранит 5.0.0: до секунд, пояс +03:00."""
    text = str(value)
    try:
        return len(text) == len("2026-01-01T00:00:00+03:00") and text.endswith("+03:00") and bool(datetime.fromisoformat(text))
    except ValueError:
        return False


def lines(point: int, table: str, columns: tuple[str, ...], got: Iterable[Row], want: Iterable[Line]) -> Iterator[Diff]:
    """Строки те же, с повторами и без порядка; первая колонка — чья строка. Расхождение называет колонку, когда строки те же, а значение другое."""
    have, need = Counter(tuple(r[c] for c in columns) for r in got), Counter(want)
    if have == need:
        return
    mine, theirs = {r[0]: r for r in have - need}, {r[0]: r for r in need - have}
    if mine.keys() != theirs.keys():
        yield Diff(point, table)
        return
    odd = {columns[i] for k in mine for i in range(1, len(columns)) if mine[k][i] != theirs[k][i]}
    yield from (Diff(point, f"{table}.{c}") for c in sorted(odd))
    if not odd:
        yield Diff(point, table)


def table(s: Seen, point: int, name: str, columns: tuple[str, ...], want: Iterable[Line]) -> Iterator[Diff]:
    return lines(point, name, columns, s.now(name, *columns), want)


def whole(s: Seen, point: int, name: str, *dropped: str) -> Iterator[Diff]:
    """Таблица «как есть», кроме снятых колонок."""
    columns = tuple(c for c in COLUMNS[name] if c not in dropped)
    return table(s, point, name, columns, (tuple(r[c] for c in columns) for r in s.was(name)))
