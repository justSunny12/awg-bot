"""store.py — хранилище модуля blocks: история эпизодов блокировки профиля.

Маски причин лежат в строках профиля и устройства — их пишут владельцы этих
строк (порты `mask_put`); здесь — только запись о закрытом эпизоде: какие
причины сняли последними, когда и почему.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        """Транзакция ядра — составному действию модуля: записи соседей внутри неё — её часть."""
        return self._db.tx(immediate=immediate)

    def archive(self, profile: int, mask: int, reason: str, at: str) -> None:
        """Эпизод блокировки профиля закрыт: снятая маска — в историю."""
        if not mask:
            return
        with self._db.tx() as cur:
            cur.execute("INSERT INTO client_block_histories (client_id, block_reason, archived_at, close_reason) "
                        "VALUES (?, ?, ?, ?)", (profile, mask, at, reason))

    def history_purge(self, table: str, cutoff_iso: str, batch_size: int) -> int:
        """Пачка записей истории старше `cutoff_iso` — прочь (зовётся в транзакции вызывающего);
        ответ — сколько снято."""
        if table != "client_block_histories":
            raise ValueError(f"история {table!r} — не этого модуля")
        return int(self._db.conn().execute(f"DELETE FROM {table} WHERE rowid IN ("
                                           f"  SELECT rowid FROM {table} WHERE archived_at < ? LIMIT ?)",
                                           (cutoff_iso, batch_size)).rowcount)
