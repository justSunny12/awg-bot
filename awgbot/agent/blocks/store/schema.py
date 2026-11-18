"""schema.py — таблицы модуля blocks: причины профиля и устройства, эпизоды блокировки профиля,
причины снятого устройства.

Строка причин заводится первой причиной и остаётся с нулём: «нет строки» и «ноль» значат одно —
причин нет. Внешние ключи на профиль и устройство — без каскада: таблицы решений, их строки
убирают исполнения портов `users.Dependents`, `devices.Lifecycle` этого модуля (снимок — в историю).
У историй ключей нет: запись переживает свой профиль и своё устройство.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

BLOCK_PROFILE: Final = Table("block_profile", ("""
CREATE TABLE block_profile (
    profile_id INTEGER PRIMARY KEY REFERENCES clients(id),
    reasons    INTEGER NOT NULL                  -- маска причин (`_bits.py`)
)""",))

BLOCK_DEVICE: Final = Table("block_device", ("""
CREATE TABLE block_device (
    device_id  INTEGER PRIMARY KEY REFERENCES devices(id),
    reasons    INTEGER NOT NULL
)""",))

CLIENT_BLOCK_HISTORIES: Final = Table("client_block_histories", ("""
CREATE TABLE client_block_histories (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id    INTEGER NOT NULL,
    block_reason INTEGER NOT NULL,               -- снятая маска эпизода
    archived_at  TEXT    NOT NULL,
    close_reason TEXT                            -- `unblocked` | `deleted` | `upgraded`
)""", """
CREATE INDEX client_block_histories_at ON client_block_histories(archived_at)""", """
CREATE INDEX client_block_histories_client ON client_block_histories(client_id)"""))

DEVICE_BLOCK_HISTORIES: Final = Table("device_block_histories", ("""
CREATE TABLE device_block_histories (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id    INTEGER NOT NULL,
    client_id    INTEGER,                        -- владелец на момент снятия
    reasons      INTEGER NOT NULL,               -- маска на момент снятия записи
    archived_at  TEXT    NOT NULL,
    close_reason TEXT
)""", """
CREATE INDEX device_block_histories_at ON device_block_histories(archived_at)"""))

TABLES: Final[tuple[Table, ...]] = (BLOCK_PROFILE, BLOCK_DEVICE, CLIENT_BLOCK_HISTORIES, DEVICE_BLOCK_HISTORIES)
HISTORIES: Final[tuple[History, ...]] = (History("client_block_histories", "archived_at"),
                                         History("device_block_histories", "archived_at"))

__all__ = ["BLOCK_DEVICE", "BLOCK_PROFILE", "CLIENT_BLOCK_HISTORIES", "DEVICE_BLOCK_HISTORIES", "HISTORIES",
           "TABLES"]
