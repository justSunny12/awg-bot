"""store.py — хранилище модуля blocks: история эпизодов блокировки профиля.

Маски причин лежат в строках профиля и устройства — их пишут владельцы этих
строк (порты `mask_put`); здесь — только запись о закрытом эпизоде: какие
причины сняли последними, когда и почему.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)

    def archive(self, profile: int, mask: int, reason: str, at: str) -> None:
        """Эпизод блокировки профиля закрыт: снятая маска — в историю."""
        if not mask:
            return
        with self._db.tx() as cur:
            cur.execute("INSERT INTO client_block_histories (client_id, block_reason, archived_at, close_reason) "
                        "VALUES (?, ?, ?, ?)", (profile, mask, at, reason))
