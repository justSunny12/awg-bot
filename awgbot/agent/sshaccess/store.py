"""store.py — хранилище модуля sshaccess: что уже сказано администратору.

Две отметки ключами состояния модуля (`st_sshaccess`): порт, о расхождении с
которым такт уже сказал, и состав имён списка входа, из-за которых вход открыт
всем. Пустая строка — сказать нечего; отметки нет — тоже.

Записи — счётчики, а не данные: отметки ставятся тактом и о смене данных
установки не говорят (вид транзакции — у ядра).
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

DRIFT_SEEN: Final = "ssh_port_drift_seen"
OPEN_SEEN: Final = "ssh_open_unresolved_seen"


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _get(self, key: str) -> str:
        return state.get(self._db.conn(), key) or ""

    def _put(self, key: str, value: str) -> None:
        # то же значение не пишется вовсе: такт идёт каждые несколько минут
        if state.put(self._db.conn(), key, value, skip_same=True):
            self._kernel.note(COUNTERS)

    def _clear(self, key: str) -> None:
        # снимается только поставленная отметка: пустой ключ такт не заводит
        if self._get(key):
            self._put(key, "")

    # ── расхождение порта ────────────────────────────────────────────────────

    def drift_seen(self) -> str:
        """Порт sshd, о котором уже сказано; пусто — не говорили."""
        return self._get(DRIFT_SEEN)

    def drift_seen_put(self, listening: int) -> None:
        self._put(DRIFT_SEEN, str(listening))

    def drift_clear(self) -> None:
        self._clear(DRIFT_SEEN)

    # ── вход открыт всем ─────────────────────────────────────────────────────

    def open_seen(self) -> str:
        """Состав имён (через запятую, по алфавиту), о котором уже сказано."""
        return self._get(OPEN_SEEN)

    def open_seen_put(self, names: str) -> None:
        self._put(OPEN_SEEN, names)

    def open_clear(self) -> None:
        self._clear(OPEN_SEEN)
