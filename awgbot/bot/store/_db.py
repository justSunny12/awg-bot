"""_db.py — часть хранилища бота: файл, его таблицы и транзакции.

Соединение — на одну операцию: открыть, сделать, закрыть. Хранилище не держит файл
открытым между вызовами — в процессе их может быть несколько (основной бот, гость
со своей базой зоны, тесты на временных каталогах), и ни одно не живёт дольше
своего вызова. Все операции одного файла идут под одним замком процесса:
«прочитал — решил — записал» (история меню, список служебных сообщений, вытеснение
снимков) не перетирает параллельную правку из другого потока, а вложенная
транзакция — часть внешней (её соединение, один коммит).

Вид транзакции — как у прежнего хранения в общей базе: правки живого меню и
служебных сообщений — данные (`DATA`), снимки, записи сообщений и снятие истории
меню — счётчики (`COUNTERS`); подписчики коммита получают вид внешней транзакции.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Callable, Iterator

DATA = "data"
COUNTERS = "counters"
BUSY_MS = 5000
SCHEMA_VERSION = 2                  # 2 — отметки интерфейса (ui_mark)

# nav — живое меню чата (at — когда указатель переставлен); content — служебные сообщения
# к уборке при возврате в меню (порядок — порядок выдачи); nav_history — все меню чата
# для повторного /start; list_snap — снимки и отметки «больше не хранится» (тело — JSON
# прежнего вида, chat — для отбора своего чата в SQL); list_msg — записи сообщений;
# meta — отметки самого хранилища (перенос из прежней базы); ui_mark — какое сообщение чата что
# показывает (store/marks; таблицу добавил шаг 2: прежний файл получает её при первом открытии)
DDL = """
CREATE TABLE IF NOT EXISTS nav (
    chat     INTEGER PRIMARY KEY,
    message  INTEGER,
    at       TEXT
);
CREATE TABLE IF NOT EXISTS content (
    chat     INTEGER NOT NULL,
    message  INTEGER NOT NULL,
    UNIQUE (chat, message)
);
CREATE TABLE IF NOT EXISTS nav_history (
    chat     INTEGER NOT NULL,
    seq      INTEGER NOT NULL,
    message  INTEGER NOT NULL,
    PRIMARY KEY (chat, seq)
);
CREATE TABLE IF NOT EXISTS list_snap (
    key      TEXT PRIMARY KEY,
    chat     INTEGER NOT NULL,
    body     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS list_msg (
    chat     INTEGER NOT NULL,
    mid      INTEGER NOT NULL,
    body     TEXT NOT NULL,
    PRIMARY KEY (chat, mid)
);
CREATE TABLE IF NOT EXISTS meta (
    key      TEXT PRIMARY KEY,
    value    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ui_mark (
    name     TEXT PRIMARY KEY,
    chat     INTEGER NOT NULL,
    message  INTEGER NOT NULL,
    body     TEXT NOT NULL
);
"""

CommitHook = Callable[[str], None]


class Files:
    """Файл хранилища: соединение на операцию, замок, транзакции и подписчики коммита.
    `on_open(conn)` — после открытия и схемы, под замком (перенос из прежней базы)."""

    def __init__(self, path: str, on_open: Callable[[sqlite3.Connection], None] | None = None, *,
                 busy_ms: int = BUSY_MS) -> None:
        self.path = path
        self._on_open = on_open
        self._busy_ms = int(busy_ms)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None      # соединение идущей операции (под замком)
        self._kind: str | None = None
        self._hooks: list[CommitHook] = []

    def on_commit(self, fn: CommitHook) -> None:
        """fn(вид) — после коммита каждой внешней транзакции; сбой подписчика не роняет запись."""
        with self._lock:
            self._hooks.append(fn)

    def drop_hook(self, fn: CommitHook) -> None:
        with self._lock:
            self._hooks = [h for h in self._hooks if h is not fn]

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=self._busy_ms / 1000, isolation_level=None,
                               check_same_thread=False)
        try:
            conn.execute(f"PRAGMA busy_timeout = {self._busy_ms}")
            if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                conn.executescript(DDL + f"PRAGMA user_version = {SCHEMA_VERSION};")
            if self._on_open is not None:
                self._on_open(conn)
        except BaseException:
            conn.close()
            raise
        return conn

    def note(self, kind: str) -> None:
        """Вид идущей транзакции: данные главнее счётчиков."""
        if self._kind != DATA:
            self._kind = kind

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Чтение: внутри транзакции — её соединение, иначе своё на время чтения."""
        with self._lock:
            if self._conn is not None:
                yield self._conn
                return
            conn = self._open()
            try:
                yield conn
            finally:
                conn.close()

    @contextmanager
    def tx(self, kind: str = DATA) -> Iterator[sqlite3.Connection]:
        """Транзакция с замком записи с первой строки; вложенная — часть внешней. Подписчики
        коммита — после него и вне замка: подписчик может снова позвать хранилище."""
        with self._lock:
            if self._conn is not None:
                self.note(kind)
                yield self._conn
                return
            conn = self._open()
            self._conn, self._kind = conn, kind
            try:
                conn.execute("BEGIN IMMEDIATE")      # замок не взят — исключение, соединение закрыто
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
                done, hooks = self._kind or DATA, tuple(self._hooks)
            finally:
                self._conn, self._kind = None, None
                conn.close()
        for fn in hooks:
            try:
                fn(done)
            except Exception:                                 # noqa: BLE001 — подписчик не роняет запись
                pass
