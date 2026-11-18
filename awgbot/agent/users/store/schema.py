"""schema.py — таблицы модуля users: строка профиля и её снимки при снятии.

Чей профиль — номер участника (`participant_id`): участник — модуля идентичности, его уход оставляет
профиль без участника (`ON DELETE SET NULL`), а не уносит его. Причин блокировки, разрешения доступа
через шлюзы, аккаунтов и кода приглашения в строке нет — они у своих модулей. Внешних ключей на эту
таблицу у соседей без каскада: свои строки по профилю каждый убирает сам, когда профиль уходит
(порт `Dependents`), а устройства профиля снимает сценарий до строки профиля — оставшееся устройство
держит строку (отказ базы — `failed{not_empty}`).

У истории ключа на `clients` нет: снимок снятого профиля переживает свою строку.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

CLIENTS: Final = Table("clients", ("""
CREATE TABLE clients (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id    INTEGER UNIQUE REFERENCES participants(id) ON DELETE SET NULL,
                                                 -- чей профиль; NULL — приглашение не предъявлено, служебный
    name              TEXT    NOT NULL,          -- пусто — назовёт показ (профиль администратора, держатель)
    device_limit      INTEGER NOT NULL DEFAULT 1,            -- мест под устройства; 0 — без предела
    activation_status TEXT    NOT NULL DEFAULT 'pending',
    is_service        INTEGER NOT NULL DEFAULT 0,
                                                 -- служебный: пиры ядра, которых сервер не заводил
    created_at        TEXT    NOT NULL,
    kind              TEXT    NOT NULL DEFAULT 'owner'
                                                 -- owner — со своей подпиской; guest — держатель переданных
)""",))

CLIENTS_HISTORIES: Final = Table("clients_histories", ("""
CREATE TABLE clients_histories (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id    INTEGER NOT NULL,               -- номер снятого профиля
    who          TEXT,                           -- чей был: основная привязка чата словом (`telegram:<номер>`)
    name         TEXT,
    device_limit INTEGER,
    is_service   INTEGER,
    created_at   TEXT,
    archived_at  TEXT    NOT NULL,
    close_reason TEXT                            -- `deleted` | `upgraded`
)""", """
CREATE INDEX clients_histories_at ON clients_histories(archived_at)"""))

TABLES: Final[tuple[Table, ...]] = (CLIENTS, CLIENTS_HISTORIES)
HISTORIES: Final[tuple[History, ...]] = (History("clients_histories", "archived_at"),)

__all__ = ["CLIENTS", "CLIENTS_HISTORIES", "HISTORIES", "TABLES"]
