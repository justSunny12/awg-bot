"""store.py — хранилище модуля users: строки профилей.

Строка профиля здесь — только таблица `clients`. Подписка и квота профиля,
которые заводятся вместе с ней, — таблицы своих модулей: их строки этот модуль
не пишет, а просит завести (порт `Profiles` в `ops.py`).

Маска причин блокировки меняется одним `UPDATE` с побитовой операцией: чтение,
правка и запись из двух потоков теряли бы бит, поставленный между ними.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

_COLS: Final = ("id, name, kind, is_service, activation_status, participant_id, device_limit, block_reason, "
                "routing_allowed, created_at")

Row = sqlite3.Row


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, profile: int) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM clients WHERE id = ?", (profile,)).fetchone()
        return row

    def page(self, after: int, limit: int) -> list[Row]:
        """Профили без служебного, по возрастанию номера, начиная за `after`."""
        return list(self._q(f"SELECT {_COLS} FROM clients WHERE is_service = 0 AND id > ? ORDER BY id LIMIT ?",
                            (after, limit)))

    def of_participant(self, participant: int) -> Row | None:
        """Профиль участника (у участника он один); служебный ничей."""
        row: Row | None = self._q(f"SELECT {_COLS} FROM clients WHERE participant_id = ? AND is_service = 0",
                                  (participant,)).fetchone()
        return row

    def service(self) -> int | None:
        row = self._q("SELECT id FROM clients WHERE is_service = 1 ORDER BY id LIMIT 1").fetchone()
        return None if row is None else int(row["id"])

    # ── запись ───────────────────────────────────────────────────────────────

    def insert(self, name: str, device_limit: int, at: str, *, kind: str = "owner", state: str = "pending") -> int:
        """Строка профиля без участника; подписку и квоту к ней заводит вызывающий."""
        cur = self._q("INSERT INTO clients (name, device_limit, activation_status, is_service, created_at, kind) "
                      "VALUES (?, ?, ?, 0, ?, ?)", (name, device_limit, state, at, kind))
        return int(cur.lastrowid or 0)

    def participant_put(self, profile: int, participant: int | None) -> None:
        self._q("UPDATE clients SET participant_id = ? WHERE id = ?", (participant, profile))

    def activate(self, profile: int, participant: int) -> None:
        """Профиль получает участника и становится активным — одной записью."""
        self._q("UPDATE clients SET participant_id = ?, activation_status = 'active' WHERE id = ?",
                (participant, profile))

    def state_put(self, profile: int, state: str) -> None:
        self._q("UPDATE clients SET activation_status = ? WHERE id = ?", (state, profile))

    def limit_put(self, profile: int, device_limit: int) -> None:
        self._q("UPDATE clients SET device_limit = ? WHERE id = ?", (device_limit, profile))

    def mask(self, profile: int, or_bits: int, and_bits: int) -> int | None:
        """Маска = (маска | or_bits) & and_bits; ответ — маска после записи, `None` — профиля нет."""
        with self._db.tx() as cur:
            cur.execute("UPDATE clients SET block_reason = (block_reason | ?) & ? WHERE id = ?",
                        (or_bits, and_bits, profile))
            row = cur.execute("SELECT block_reason FROM clients WHERE id = ?", (profile,)).fetchone()
        return None if row is None else int(row["block_reason"])
