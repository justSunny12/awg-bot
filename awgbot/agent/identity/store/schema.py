"""schema.py — таблицы модуля identity: участники, роли без профиля, привязки, коды.

Внешние ключи на `participants` — каскадом: таблицы одного модуля, участник уходит со своими
ролями и привязками одной записью. У цели кода (`claims.target_id`) ключа в базе нет: цель — профиль
или устройство, смотря по назначению, их таблицы — других модулей (условная ссылка — запись
реестра владения).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

PARTICIPANTS: Final = Table("participants", ("""
CREATE TABLE participants (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL DEFAULT '',     -- подпись в текстах, если у профиля имени нет
    created_at  TEXT    NOT NULL
)""",))

PARTICIPANT_ROLES: Final = Table("participant_roles", ("""
CREATE TABLE participant_roles (
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    role           TEXT    NOT NULL CHECK (role IN ('admin', 'peer_admin')),
    PRIMARY KEY (participant_id, role)
)""",))

# основная привязка участника и все его привязки ищутся по участнику — на каждой строке профиля
IDENTITIES: Final = Table("identities", ("""
CREATE TABLE identities (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    provider       TEXT    NOT NULL,             -- перечень — поставщики договора, без CHECK
    subject        TEXT    NOT NULL,             -- '123456789' | 'root'
    label          TEXT    NOT NULL DEFAULT '',  -- имя у поставщика
    handle         TEXT    NOT NULL DEFAULT '',  -- короткое имя у поставщика
    seen_at        TEXT,                         -- когда аккаунт писал (или имя сверяли) в последний раз
    seen_by        TEXT,                         -- какому адаптеру писал; пусто — не писал ни одному
    created_at     TEXT    NOT NULL,
    UNIQUE (provider, subject)
)""", """
CREATE INDEX identities_participant ON identities(participant_id, provider)"""))

# один живой код на профиль или устройство: перевыпуск заменяет
CLAIMS: Final = Table("claims", ("""
CREATE TABLE claims (                            -- коды: приглашения, передачи устройств, код администратора
    code_sha256    TEXT PRIMARY KEY,
    purpose        TEXT NOT NULL CHECK (purpose IN ('profile', 'holder', 'admin')),
    target_id      INTEGER,                      -- профиль | устройство | NULL
    mode           TEXT NOT NULL DEFAULT '' CHECK (mode IN ('', 'first', 'add', 'replace')),
                                                 -- вид кода администратора; у кодов с целью пусто
    expires_at     TEXT,                         -- NULL — до использования (коды с целью)
    created_by     TEXT NOT NULL,                -- актор
    created_at     TEXT NOT NULL
)""", """
CREATE UNIQUE INDEX claims_target ON claims(purpose, target_id) WHERE target_id IS NOT NULL"""))

TABLES: Final[tuple[Table, ...]] = (PARTICIPANTS, PARTICIPANT_ROLES, IDENTITIES, CLAIMS)
HISTORIES: Final[tuple[History, ...]] = ()

__all__ = ["CLAIMS", "HISTORIES", "IDENTITIES", "PARTICIPANTS", "PARTICIPANT_ROLES", "TABLES"]
