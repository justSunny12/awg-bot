"""schema.py — таблицы модуля routing: разрешение профилю, переключатель устройства, личный список адресов,
живость слота, источники общих списков.

Ссылки на профиль и устройство — без каскада в базе: строки уходящих профилей и устройств убирают
исполнения портов `users.Dependents.profile_leaving` и `devices.Lifecycle.device_leaving` этого модуля в
транзакции снятия. Номер слота — не ссылка: у запасных слотов (пара, зона) строки слота нет.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

ROUTING_GRANT: Final = Table("routing_grant", ("""
CREATE TABLE routing_grant (
    profile_id INTEGER PRIMARY KEY REFERENCES clients(id),
    granted_at TEXT NOT NULL
)""",))

ROUTING_DEVICE: Final = Table("routing_device", ("""
CREATE TABLE routing_device (
    device_id INTEGER PRIMARY KEY REFERENCES devices(id),
    is_on     INTEGER NOT NULL
)""",))

ROUTING_DOMAIN: Final = Table("routing_domain", ("""
CREATE TABLE routing_domain (
    profile_id INTEGER NOT NULL REFERENCES clients(id),
    domain     TEXT    NOT NULL,
    added_at   TEXT    NOT NULL,
    PRIMARY KEY (profile_id, domain)
)""",))

ROUTING_SLOT: Final = Table("routing_slot", ("""
CREATE TABLE routing_slot (
    slot_id    INTEGER PRIMARY KEY,
    up_streak  INTEGER NOT NULL DEFAULT 0,         -- хороших замеров подряд (с потолком)
    announced  TEXT    NOT NULL DEFAULT '',        -- '1' — о недоступности сказано
    down_since TEXT    NOT NULL DEFAULT ''         -- момент падения (секунды эпохи); пусто — не лежит
)""",))

ROUTING_SOURCE: Final = Table("routing_source", ("""
CREATE TABLE routing_source (
    url        TEXT PRIMARY KEY,
    last_count INTEGER NOT NULL DEFAULT 0,         -- последнее ненулевое число записей
    bad        TEXT    NOT NULL DEFAULT '',        -- подтверждённая беда: '' | down | gone | empty
    err        TEXT    NOT NULL DEFAULT '',        -- текст системы последней неудачи
    fails      INTEGER NOT NULL DEFAULT 0,         -- неудач подряд — для добора попыток
    said       TEXT    NOT NULL DEFAULT ''         -- о какой беде уже сказано
)""",))

TABLES: Final[tuple[Table, ...]] = (ROUTING_GRANT, ROUTING_DEVICE, ROUTING_DOMAIN, ROUTING_SLOT, ROUTING_SOURCE)
HISTORIES: Final[tuple[History, ...]] = ()

__all__ = ["HISTORIES", "ROUTING_DEVICE", "ROUTING_DOMAIN", "ROUTING_GRANT", "ROUTING_SLOT", "ROUTING_SOURCE",
           "TABLES"]
