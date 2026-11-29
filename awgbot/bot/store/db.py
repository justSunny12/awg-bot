"""Своя база бота `ui.db`: одно соединение на процесс, запись — в потоке, вид файла — отметкой.

База держит только показ (живое меню, история меню, служебные сообщения, служебные отметки процесса);
решений о предмете в ней нет — они у агента. Файл чужого вида не открывается и не трогается: схему
поверх чужих таблиц бот не накатывает, иначе испорченный или подложенный файл молча стал бы «своим».
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import stat
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Concatenate, Literal, ParamSpec, TypeVar

from .schema import DDL, KIND, KIND_KEY

FILE = "ui.db"
FILE_MODE = 0o600
DIR_MODE = 0o700

Why = Literal["foreign"]

P = ParamSpec("P")
T = TypeVar("T")


class Refused(Exception):
    """База не открыта: `why` — код причины, `found` — отметка вида в файле (None — её нет или файл не база)."""

    def __init__(self, why: Why, path: Path, found: str | None) -> None:
        super().__init__(why, str(path), found)
        self.why: Why = why
        self.path = path
        self.found = found


class Db:
    """Соединение с `ui.db`. Соединение одно и общее для потоков: каждое обращение — под замком
    процесса, запись — одной транзакцией `BEGIN IMMEDIATE`. Из цикла событий — только `run`."""

    def __init__(self, con: sqlite3.Connection, path: Path) -> None:
        self._con = con
        self._lock = threading.Lock()
        self.path = path

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Cursor]:
        """Транзакция записи: чтение и запись внутри — под одним замком, исключение — откат."""
        with self._lock:
            cur = self._con.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                yield cur
            except BaseException:
                cur.execute("ROLLBACK")
                raise
            cur.execute("COMMIT")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Cursor]:
        """Чтение без транзакции записи: соединение общее — замок всё равно нужен."""
        with self._lock:
            yield self._con.cursor()

    async def run(self, fn: Callable[Concatenate[Db, P], T], *args: P.args, **kw: P.kwargs) -> T:
        """Вызвать функцию хранилища над этой базой в потоке: диск и ожидание замка не держат цикл событий."""
        return await asyncio.to_thread(fn, self, *args, **kw)

    def close(self) -> None:
        with self._lock:
            self._con.close()


def _dir(directory: Path) -> None:
    directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    # каталог мог прийти от systemd с иным режимом: база — только для процесса бота
    if stat.S_IMODE(directory.stat().st_mode) != DIR_MODE:
        directory.chmod(DIR_MODE)


def _file(path: Path) -> None:
    # файл создаётся сразу с правами 0600 до того, как sqlite его откроет: иначе он появился бы с umask процесса
    fd = os.open(path, os.O_RDWR | os.O_CREAT, FILE_MODE)
    os.close(fd)
    if stat.S_IMODE(path.stat().st_mode) != FILE_MODE:
        path.chmod(FILE_MODE)


def _kind(con: sqlite3.Connection, path: Path) -> str | None:
    """Отметка вида; None — база пустая (своя, ещё не размеченная). Файл не база или чужой вид — отказ."""
    try:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.DatabaseError:
        raise Refused("foreign", path, None) from None
    if not names:
        return None
    row = con.execute("SELECT value FROM ui_meta WHERE key = ?", (KIND_KEY,)).fetchone() \
        if "ui_meta" in names else None
    found = str(row[0]) if row else None
    if found != KIND:
        raise Refused("foreign", path, found)
    return found


def open_db(directory: Path, ddl: Sequence[str] = DDL) -> Db:
    """Открыть (создать) `ui.db` в каталоге данных бота и досоздать таблицы `ddl` одной транзакцией.

    Отметка вида ставится только при разметке пустой базы; у размеченной — досоздаются недостающие таблицы."""
    _dir(directory)
    path = directory / FILE
    fresh = not path.exists()
    if fresh:
        _file(path)
    con = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    try:
        kind = None if fresh else _kind(con, path)
        if not fresh:
            _file(path)
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            for stmt in ddl:
                cur.execute(stmt)
            if kind is None:
                cur.execute("INSERT INTO ui_meta (key, value) VALUES (?, ?)", (KIND_KEY, KIND))
        except BaseException:
            cur.execute("ROLLBACK")
            raise
        cur.execute("COMMIT")
    except BaseException:
        con.close()
        raise
    return Db(con, path)
