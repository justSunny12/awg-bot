"""_ctx.py — общий контекст частей хранилища журнала: ядро, классы реестра, порт счётчиков, каталог сегментов, вид
сборки и правило «на диск» (`synchronous = FULL`).

Части хранилища (строка эпохи, смена роли, свои события, триггеры, …) получают один `Ctx` и не знают друг о друге;
фасад `store.Store` собирает их. Связь, которую часть не может взять сама (откат отложенного хвоста для
`rearm`), — полем контекста: его заполняет сборка той части, что её исполняет.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from typing import Callable, Final, Iterator

from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.reserve.journal.store.api import Counters
from awgbot.agent.reserve.journal.store.classes import Classes
from awgbot.agent.reserve.journal.store.model import Num
from awgbot.agent.reserve.journal.store.schema import META
from awgbot.proto.owners import Registry

OWNER: Final = "reserve"

# Момент смены роли пишет SQL — часов у хранилища нет: момент до секунд с поясом (UTC), форма `proto.types.Moment`.
NOW_SQL: Final = "strftime('%Y-%m-%dT%H:%M:%S', 'now') || '+00:00'"

# Откат отложенного хвоста по точку в транзакции вызывающего: сколько откачено (часть хвоста; `rearm` с
# `finalize_at` зовёт его той же транзакцией).
FinalizeHeld = Callable[[sqlite3.Cursor, Num], Num]


@dataclass
class Ctx:
    kernel: Kernel
    registry: Registry
    classes: Classes
    counters: Counters
    keep_dir: str
    guest: bool
    finalize_held: FinalizeHeld | None = None
    _flushed: threading.local = field(default_factory=threading.local)

    def reader(self, cur: sqlite3.Cursor | None = None) -> sqlite3.Cursor | sqlite3.Connection:
        """Чем читать: транзакция вызывающего или соединение ядра (чтение ничего не фиксирует)."""
        return cur if cur is not None else self.kernel.conn()

    def tx(self, *, immediate: bool = False) -> AbstractContextManager[sqlite3.Cursor]:
        return self.kernel.tx(immediate=immediate, owner=OWNER)

    def counters_only(self) -> None:
        """Записи журнала в своей транзакции — не данные пользователей: пакет переезда по ним не собирать."""
        self.kernel.note(COUNTERS)

    def has_journal(self, con: sqlite3.Cursor | sqlite3.Connection) -> bool:
        """Таблицы журнала размечены в базе — сверкой `sqlite_master`, не по тексту ошибки базы."""
        return con.execute("SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?",
                           (META,)).fetchone() is not None

    @contextmanager
    def _full(self) -> Iterator[sqlite3.Cursor]:
        """Своя транзакция под `synchronous = FULL`, после — снова `NORMAL`. Уровень сохранности SQLite меняет только
        вне транзакции, поэтому — только из потока, у которого транзакции нет."""
        conn = self.kernel.conn()
        conn.execute("PRAGMA synchronous = FULL")
        try:
            with self.tx() as cur:
                yield cur
        finally:
            conn.execute("PRAGMA synchronous = NORMAL")

    def full(self) -> AbstractContextManager[sqlite3.Cursor]:
        """Своя транзакция под `synchronous = FULL` — состояние, которое пропажа питания не вправе откатить
        (пачки счётчиков: повтор обязан выйти той же пачкой)."""
        return self._full()

    def durable(self, *, counters: bool = False) -> None:
        """Пустая правка строки эпохи под `synchronous = FULL`. База живёт в WAL с `NORMAL`: обычный коммит до диска
        не доходит, пока не пройдёт чекпоинт, и пропажа питания откатывает все такие коммиты разом; коммит под `FULL`
        синхронизирует журнал WAL целиком — вместе с кадрами прежних коммитов."""
        with self._full() as cur:
            cur.execute(f"UPDATE {META} SET id = id WHERE id = 1")
            if counters:
                self.counters_only()

    def epoch_to_disk(self) -> None:
        """Переход эпохи в транзакции вызывающего — на диск сразу после её фиксации: уровень сохранности внутри
        идущей транзакции SQLite не меняет («Safety level may not be changed inside a transaction»), поэтому за
        фиксацией идёт пустая правка под `FULL` (тот же приём, что `durable`). Откат транзакции действие снимает.
        Несколько переходов одной транзакции — одна правка: действия после фиксации идут подряд после одного
        коммита, и второе видит, что после коммита, за которым оно шло, правка уже была."""

        def flush() -> None:
            if self.kernel.conn().in_transaction:
                return                                    # курсор не из транзакции ядра: фиксации ещё не было
            if getattr(self._flushed, "at", None) == self.kernel.commits:
                return
            self.durable(counters=True)
            self._flushed.at = self.kernel.commits

        self.kernel.after_commit(flush)


__all__ = ["Ctx", "FinalizeHeld", "NOW_SQL", "OWNER"]
