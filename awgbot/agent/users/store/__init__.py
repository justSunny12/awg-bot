"""store — хранилище модуля users: строки профилей и их снимки. Таблицы — `schema.py`.

Строка профиля — только таблица `clients`: срок, предел трафика, причины блокировки, доступ через
шлюзы у профиля — строки своих модулей, ленивые (нет строки — нет условия); этот модуль их не
заводит и не читает. Ключей состояния у модуля нет.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final, Sequence

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wholedb import Ro

MODULE: Final = "users"
_FK: Final = "SQLITE_CONSTRAINT_FOREIGNKEY"

_COLS: Final = "id, name, kind, is_service, activation_status, participant_id, device_limit, created_at"
# порядок списка администратора: его профиль первым, дальше по имени без учёта регистра (как NOCASE
# базы: только латиница), затем по номеру
_BY_NAME: Final = "ORDER BY (participant_id IS NOT NULL AND participant_id = ?) DESC, name COLLATE NOCASE, id"

Row = sqlite3.Row


_MINE: Final = ("clients",)

class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: Sequence[object] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, tuple(args))

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, profile: int) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM clients WHERE id = ?", (profile,)).fetchone()
        return row

    def page_by_id(self, after: int, limit: int) -> list[Row]:
        """Профили без служебного по возрастанию номера, начиная за `after`."""
        return list(self._q(f"SELECT {_COLS} FROM clients WHERE is_service = 0 AND id > ? ORDER BY id LIMIT ?",
                            (after, limit)))

    def page_by_name(self, admin: int | None, skip: int, limit: int) -> list[Row]:
        """Профили без служебного в порядке списка администратора, пропустив `skip` первых."""
        return list(self._q(f"SELECT {_COLS} FROM clients WHERE is_service = 0 {_BY_NAME} LIMIT ? OFFSET ?",
                            (admin if admin is not None else -1, limit, skip)))

    def owners(self, admin: int | None) -> list[Row]:
        """Профили-владельцы без служебного в порядке списка администратора."""
        return list(self._q(f"SELECT {_COLS} FROM clients WHERE is_service = 0 AND kind = 'owner' {_BY_NAME}",
                            (admin if admin is not None else -1,)))

    def of_participant(self, participant: int) -> Row | None:
        """Профиль участника (у участника он один); служебный ничей."""
        row: Row | None = self._q(f"SELECT {_COLS} FROM clients WHERE participant_id = ? AND is_service = 0",
                                  (participant,)).fetchone()
        return row

    def many(self, profiles: Sequence[int]) -> list[Row]:
        """Строки названных профилей по возрастанию номера; несуществующих нет."""
        if not profiles:
            return []
        marks = ", ".join("?" for _ in profiles)
        return list(self._q(f"SELECT {_COLS} FROM clients WHERE id IN ({marks}) ORDER BY id", profiles))

    def service(self) -> int | None:
        row = self._q("SELECT id FROM clients WHERE is_service = 1 ORDER BY id LIMIT 1").fetchone()
        return None if row is None else int(row["id"])

    # ── запись ───────────────────────────────────────────────────────────────

    def insert(self, name: str, device_limit: int, at: str, *, kind: str = "owner", state: str = "pending",
               participant: int | None = None, service: bool = False) -> int:
        cur = self._q("INSERT INTO clients (participant_id, name, device_limit, activation_status, is_service, "
                      "created_at, kind) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (participant, name, device_limit, state, 1 if service else 0, at, kind))
        return int(cur.lastrowid or 0)

    def activate(self, profile: int, participant: int) -> None:
        """Профиль получает участника и становится активным — одной записью."""
        self._q("UPDATE clients SET participant_id = ?, activation_status = 'active' WHERE id = ?",
                (participant, profile))

    def name_put(self, profile: int, name: str) -> None:
        self._q("UPDATE clients SET name = ? WHERE id = ?", (name, profile))

    def limit_put(self, profile: int, device_limit: int) -> None:
        self._q("UPDATE clients SET device_limit = ? WHERE id = ?", (device_limit, profile))

    def delete(self, profile: int) -> bool:
        """Строка профиля прочь; `False` — её держит устройство профиля (`devices.client_id` без каскада: отказ
        внешнего ключа базы), ничего не удалено. Прочие отказы базы — наружу."""
        try:
            self._q("DELETE FROM clients WHERE id = ?", (profile,))
        except sqlite3.IntegrityError as e:
            if getattr(e, "sqlite_errorname", "") != _FK:
                raise
            return False
        return True

    def history_put(self, row: Row, who: str | None, at: str, reason: str) -> None:
        """Снимок профиля в историю; `who` — основная привязка чата словом или `None`."""
        self._q("INSERT INTO clients_histories (client_id, who, name, device_limit, is_service, created_at, "
                "archived_at, close_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], who, row["name"], row["device_limit"], row["is_service"], row["created_at"], at,
                 reason))

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_profiles(other: Ro) -> list[Row]:
        return other.rows(_MINE, f"SELECT {_COLS} FROM clients WHERE is_service = 0 ORDER BY id")

    @staticmethod
    def other_of_participant(other: Ro, participant: int) -> Row | None:
        return other.one(_MINE, f"SELECT {_COLS} FROM clients WHERE participant_id = ? AND is_service = 0",
                         (participant,))

    def terms_put(self, profile: int, name: str, device_limit: int, kind: str) -> None:
        self._q("UPDATE clients SET name = ?, device_limit = ?, kind = ? WHERE id = ?",
                (name, device_limit, kind, profile))


__all__ = ["MODULE", "Row", "Store"]
