"""db.py — новая база 5.0.0: схема и все строки одной транзакцией, отдельным файлом.

Файл появляется вместе с `with` и остаётся только после удачного выхода из него: любой отказ, в том числе чтения
4.2.0 посреди строк, — откат, и файла со спутниками нет. Права — 0600 до первого байта: в базе закрытые ключи. Журнал —
обычный, не WAL: готовая база — один файл, его и переставляют на место.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from types import TracebackType
from typing import Final, NoReturn

from .. import target
from ..catalog import Role
from ..errors import MoveError
from .rows import Rows

_BESIDE: Final = ("", "-journal", "-wal", "-shm")


def _refuse(what: str, e: sqlite3.Error | OSError) -> NoReturn:
    raise MoveError(what, "refused", str(getattr(e, "sqlite_errorname", None) or type(e).__name__)) from None


class NewBase:
    """`with NewBase(path, role) as new, Base(old) as base: new.put(rows)` — новая снаружи: сменилась ли прежняя база под
    чтением, `Base` узнаёт на выходе, и отказ обязан застать новую ещё не записанной. Файл уже есть — отказ: чужого и прежнего не трогаем."""

    def __init__(self, path: Path, role: Role) -> None:
        self._path = path
        self._role: Role = role

    def __enter__(self) -> NewBase:
        for end in _BESIDE:
            if os.path.lexists(f"{self._path}{end}"):
                raise MoveError(str(self._path), "exists")
        try:
            os.close(os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except OSError as e:
            _refuse(str(self._path), e)
        try:
            self._con = sqlite3.connect(self._path, isolation_level=None)
        except sqlite3.Error as e:
            self._drop()
            _refuse(str(self._path), e)
        try:
            self._con.execute("PRAGMA foreign_keys = ON")
            self._con.execute("BEGIN IMMEDIATE")
            target.create(self._con, self._role)
        except BaseException as e:
            self._undo()
            if isinstance(e, sqlite3.Error):
                _refuse(str(self._path), e)
            raise
        return self

    def __exit__(self, kind: type[BaseException] | None, value: BaseException | None,
                 tb: TracebackType | None) -> None:
        if kind is not None:
            self._undo()
            return
        try:
            self._con.execute("COMMIT")
        except sqlite3.Error as e:
            self._undo()
            _refuse(str(self._path), e)
        self._con.close()

    def _undo(self) -> None:
        self._con.close()                                    # незакрытую транзакцию SQLite откатывает сам
        self._drop()

    def _drop(self) -> None:
        for end in _BESIDE:
            Path(f"{self._path}{end}").unlink(missing_ok=True)

    def put(self, rows: Rows) -> int:
        """Строки — по порядку; сколько их легло. База их не приняла — `MoveError` с таблицей и кодом SQLite, без текста: в нём значения."""
        sql = (f"INSERT {'OR REPLACE ' if rows.over else ''}INTO {rows.table} ({', '.join(rows.columns)}) "
               f"VALUES ({', '.join('?' * len(rows.columns))})")
        try:
            done = self._con.executemany(sql, rows.values).rowcount
            if rows.last:
                self._numbered(rows.table, rows.last)
        except sqlite3.Error as e:
            _refuse(rows.table, e)
        except OverflowError:                                # число длиннее 64 бит
            raise MoveError(rows.table, "value") from None
        return max(done, 0)                                  # строк не было вовсе — sqlite3 отвечает -1

    def _numbered(self, table: str, last: int) -> None:
        """Следующий номер таблицы — после `last` и после всех её строк."""
        done = self._con.execute("UPDATE sqlite_sequence SET seq = max(seq, ?) WHERE name = ?", (last, table))
        if not done.rowcount:
            self._con.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, last))
