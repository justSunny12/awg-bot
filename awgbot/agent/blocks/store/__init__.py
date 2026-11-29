"""store — хранилище модуля blocks: маски причин профиля и устройства, истории, отметка последней
сверки ядра. Таблицы — `schema.py`.

Маска меняется одним оператором с побитовой операцией: чтение, правка и запись из двух потоков
теряли бы бит, поставленный между ними. Отметка `blocks_boot` (номер загрузки хоста при последней
сверке) — факт этого хоста: восстановление копии её сбрасывает.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.kernel.wholedb import Ro

MODULE: Final = "blocks"
BOOT: Final = "blocks_boot"

Row = sqlite3.Row


_MINE: Final = ("block_profile", "block_device")

class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._kernel: Final = kernel
        self._state: Final = State(kernel, "st_blocks", owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── причины ──────────────────────────────────────────────────────────────

    def profile(self, profile: int) -> int:
        row = self._q("SELECT reasons FROM block_profile WHERE profile_id = ?", (profile,)).fetchone()
        return 0 if row is None else int(row["reasons"])

    def device(self, device: int) -> int:
        row = self._q("SELECT reasons FROM block_device WHERE device_id = ?", (device,)).fetchone()
        return 0 if row is None else int(row["reasons"])

    def devices(self) -> dict[int, int]:
        """Устройства с причинами: номер → маска (нулевые строки — мимо)."""
        return {int(r["device_id"]): int(r["reasons"])
                for r in self._q("SELECT device_id, reasons FROM block_device WHERE reasons != 0")}

    def profiles(self) -> list[tuple[int, int]]:
        """Профили с причинами по возрастанию номера: (номер, маска)."""
        return [(int(r["profile_id"]), int(r["reasons"])) for r in
                self._q("SELECT profile_id, reasons FROM block_profile WHERE reasons != 0 ORDER BY profile_id")]

    def profile_mask(self, profile: int, add: int, keep: int) -> int:
        """Маска профиля = (маска | `add`) & `keep`; ответ — маска после записи. Строки нет и ставить
        нечего — ничего не пишется."""
        return self._mask("block_profile", "profile_id", profile, add, keep)

    def device_mask(self, device: int, add: int, keep: int) -> int:
        return self._mask("block_device", "device_id", device, add, keep)

    def _mask(self, table: str, key: str, target: int, add: int, keep: int) -> int:
        if add & keep:
            self._q(f"INSERT INTO {table} ({key}, reasons) VALUES (?, ?) "
                    f"ON CONFLICT({key}) DO UPDATE SET reasons = (reasons | ?) & ?",
                    (target, add & keep, add, keep))
        else:
            self._q(f"UPDATE {table} SET reasons = reasons & ? WHERE {key} = ? AND reasons & ? != reasons",
                    (keep, target, keep))
        row = self._q(f"SELECT reasons FROM {table} WHERE {key} = ?", (target,)).fetchone()
        return 0 if row is None else int(row["reasons"])

    def profile_drop(self, profile: int) -> None:
        self._q("DELETE FROM block_profile WHERE profile_id = ?", (profile,))

    def device_drop(self, device: int) -> None:
        self._q("DELETE FROM block_device WHERE device_id = ?", (device,))

    # ── истории ──────────────────────────────────────────────────────────────

    def profile_archive(self, profile: int, mask: int, at: str, reason: str) -> None:
        """Эпизод блокировки профиля закрыт: снятая маска — в историю."""
        self._q("INSERT INTO client_block_histories (client_id, block_reason, archived_at, close_reason) "
                "VALUES (?, ?, ?, ?)", (profile, mask, at, reason))

    def device_archive(self, device: int, owner: int | None, mask: int, at: str, reason: str) -> None:
        """Причины снимаемой записи устройства — в историю."""
        self._q("INSERT INTO device_block_histories (device_id, client_id, reasons, archived_at, close_reason) "
                "VALUES (?, ?, ?, ?, ?)", (device, owner, mask, at, reason))

    # ── отметка сверки ───────────────────────────────────────────────────────

    def boot(self) -> str | None:
        return self._state.get(BOOT)

    def boot_put(self, boot: str) -> None:
        self._state.put(BOOT, boot, skip_same=True)

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_profile(other: Ro, profile: int) -> int:
        row = other.one(_MINE, "SELECT reasons FROM block_profile WHERE profile_id = ?", (profile,))
        return 0 if row is None else int(row["reasons"])

    @staticmethod
    def other_device(other: Ro, device: int) -> int:
        row = other.one(_MINE, "SELECT reasons FROM block_device WHERE device_id = ?", (device,))
        return 0 if row is None else int(row["reasons"])

    def profile_set(self, profile: int, mask: int) -> None:
        self._set("block_profile", "profile_id", profile, mask)

    def device_set(self, device: int, mask: int) -> None:
        self._set("block_device", "device_id", device, mask)

    def _set(self, table: str, key: str, target: int, mask: int) -> None:
        """Маска строки как есть; ноль — строки нет (то же, что «причин нет»)."""
        if mask:
            self._q(f"INSERT INTO {table} ({key}, reasons) VALUES (?, ?) ON CONFLICT({key}) DO UPDATE SET "
                    "reasons = excluded.reasons", (target, mask))
        else:
            self._q(f"DELETE FROM {table} WHERE {key} = ?", (target,))


__all__ = ["BOOT", "MODULE", "Row", "Store"]
