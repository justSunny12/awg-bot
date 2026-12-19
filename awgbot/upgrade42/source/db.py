"""db.py — база 4.2.0 (`bot.db`) только чтением, одним снимком.

Весь разбор идёт в одной читающей транзакции: бот 4.2.0 при первом переносе ещё работает, и строки из разных
моментов дали бы базу, которой не было. Хвост журнала (`-wal`) читает SQLite.

Базу без журналов рядом (бот остановлен начисто) открываем `immutable`: обычное чтение такой базы заводит рядом
пустые `-wal` и `-shm`. Рядом с базой, чей журнал остался от убитого бота, SQLite заводит `-shm` — данных он не несёт,
сами база и журнал не меняются. База по ссылке — отказ: журнал лежал бы рядом с настоящим файлом, и его хвост, последние
записи, остался бы незамеченным. Обещание «файл не меняется» за SQLite проверяем сами —
при выходе из `with`: сменился файл или появился журнал — отказ `changed`.
"""
from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import suppress
from pathlib import Path
from types import TracebackType
from typing import Final, Iterator, NamedTuple, NoReturn

from ..errors import SourceError

Value = int | float | str | bytes | None
Row = dict[str, Value]
_JOURNALS: Final = ("-wal", "-journal")
BUSY_S: Final = 5.0


class Shape(NamedTuple):
    """Что лежит в базе: таблицы с их колонками (и вычисляемыми) и постоянные триггеры и представления."""
    tables: dict[str, tuple[str, ...]]
    objects: tuple[tuple[str, str], ...]


class Sound(NamedTuple):
    """Цела ли база, таблицы со ссылками в никуда и номер схемы."""
    whole: bool
    loose: tuple[str, ...]
    version: int


def _refuse(what: str, e: sqlite3.Error | OSError) -> NoReturn:
    code = getattr(e, "sqlite_errorname", None) or type(e).__name__
    raise SourceError(what, "unreadable", str(code)) from None


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _print(path: Path) -> tuple[int, int, int]:
    st = path.lstat()
    return st.st_ino, st.st_size, st.st_mtime_ns


class Base:
    """База 4.2.0, открытая на чтение: `with Base(path) as base`. Отказ любого чтения — `SourceError`."""

    def __init__(self, path: Path) -> None:
        self._path = path
        try:
            if stat.S_ISLNK(path.lstat().st_mode):
                raise SourceError(str(path), "unreadable", "link")
            self._was = _print(path)
        except FileNotFoundError:
            raise SourceError(str(path), "missing") from None
        except OSError as e:
            _refuse(str(path), e)
        if not self._was[1]:
            raise SourceError(str(path), "empty")
        self._still = not self._journals()
        uri = f"{path.absolute().as_uri()}?mode=ro" + ("&immutable=1" if self._still else "")
        try:
            self._con = sqlite3.connect(uri, uri=True, timeout=BUSY_S, isolation_level=None)
        except sqlite3.Error as e:
            _refuse(str(path), e)
        try:
            self._con.execute("BEGIN")
            self._con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()      # снимок берётся первым чтением
        except sqlite3.Error as e:
            self._con.close()
            _refuse(str(path), e)

    def __enter__(self) -> Base:
        return self

    def __exit__(self, kind: type[BaseException] | None, value: BaseException | None,
                 tb: TracebackType | None) -> None:
        self._con.close()
        if kind is None and self._still:
            with suppress(FileNotFoundError):
                if _print(self._path) == self._was and not self._journals():
                    return
            raise SourceError(str(self._path), "changed")

    def _journals(self) -> bool:
        return any(os.path.lexists(f"{self._path}{end}") for end in _JOURNALS)

    def shape(self) -> Shape:
        """Таблицы базы, кроме служебных SQLite, с колонками; триггеры и представления."""
        try:
            found = self._con.execute("SELECT type, name FROM sqlite_master WHERE type <> 'index' "
                                      "ORDER BY type, name").fetchall()
            tables = {name: tuple(c[1] for c in self._con.execute(f"PRAGMA table_xinfo({_quoted(name)})"))
                      for kind, name in found if kind == "table" and not name.startswith("sqlite_")}
        except sqlite3.Error as e:
            _refuse(str(self._path), e)
        return Shape(tables, tuple((kind, name) for kind, name in found if kind != "table"))

    def rows(self, table: str, columns: tuple[str, ...]) -> Iterator[Row]:
        """Строки таблицы по порядку строк: имя колонки → значение. Колонки — явно: их порядок у живых баз свой."""
        sql = f"SELECT {', '.join(map(_quoted, columns))} FROM {_quoted(table)} ORDER BY rowid"
        try:
            for row in self._con.execute(sql):
                yield dict(zip(columns, row))
        except sqlite3.Error as e:
            _refuse(table, e)

    def filled(self) -> frozenset[str]:
        """Таблицы, где есть хоть одна строка."""
        tables = self.shape().tables
        try:
            return frozenset(t for t in tables if self._con.execute(f"SELECT EXISTS (SELECT 1 FROM {_quoted(t)})").fetchone()[0])
        except sqlite3.Error as e:
            _refuse(str(self._path), e)

    def sound(self) -> Sound:
        """Цела ли база: слова самого SQLite о ней — в них имена, а не значения."""
        try:
            whole = self._con.execute("PRAGMA integrity_check(1)").fetchone()[0] == "ok"
            loose = {str(r[0]) for r in self._con.execute("PRAGMA foreign_key_check")}
            return Sound(whole, tuple(sorted(loose)), int(self._con.execute("PRAGMA user_version").fetchone()[0]))
        except sqlite3.Error as e:
            _refuse(str(self._path), e)

    def copy(self, path: Path) -> None:
        """Снимок этой же читающей транзакции отдельным файлом (0600); файл уже есть — отказ."""
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            into = sqlite3.connect(path)
            try:
                self._con.backup(into)
            finally:
                into.close()
        except (sqlite3.Error, OSError) as e:
            _refuse(str(path), e)

    def sequences(self) -> dict[str, int]:
        """Счётчики номеров (`sqlite_sequence`): таблица → последний выданный номер."""
        out: dict[str, int] = {}
        for row in self.rows("sqlite_sequence", ("name", "seq")):
            name, seq = row["name"], row["seq"]
            if not isinstance(name, str) or not isinstance(seq, int):
                raise SourceError("sqlite_sequence", "unreadable")
            out[name] = seq
        return out
