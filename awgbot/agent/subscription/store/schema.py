"""schema.py — таблицы модуля subscription: срок, отсрочка, приостановка и их истории.

Строки ленивые: нет строки срока — подписка без срока; нет строки отсрочки — её не брали; нет строки
приостановки — приостановки нет и счёт пуст. Строка приостановки живёт и вне приостановки — ради счёта
дней и израсходованного за период; новый период её снимает целиком. Таблицы — решения: внешние ключи
на `clients` без каскада, строки уходящего профиля снимает исполнение порта ухода профиля. У историй
ключей в базе нет: история переживает то, о чём она. Индекса по концу срока нет: диапазоном по концу не
читает ни один запрос — модуль читает сроки целиком (`states`), а счёт истёкших в плане восстановления
(`backups/plan.py`) отбирает активные сроки с концом (`status`, `period_end IS NOT NULL`) и сравнивает конец с
часами в коде; запросу раз на восстановление индекс не окупился бы, а каждую запись срока удорожал бы.

Форма приостановки: у приостановки владельца и срочной администратора конец срока при входе сдвинут
вперёд на взятые дни; у открытой администратора конец на её время пуст, настоящий — в
`pause_saved_end`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

CLIENT_SUBSCRIPTION: Final = Table("client_subscription", ("""
CREATE TABLE client_subscription (
    client_id           INTEGER PRIMARY KEY REFERENCES clients(id),
    period_start        TEXT,                         -- момент хранения
    period_end          TEXT,                         -- пусто — без срока либо открытая приостановка
    period_kind         TEXT,                         -- day | week | month | year | never
    status              TEXT    NOT NULL DEFAULT 'active',   -- active | expired
    notified_thresholds TEXT    NOT NULL DEFAULT ''   -- пороги «скоро истечёт», о которых сказано, через запятую
)""",))

CLIENT_GRACE: Final = Table("client_grace", ("""
CREATE TABLE client_grace (
    client_id           INTEGER PRIMARY KEY REFERENCES clients(id),
    grace_used          INTEGER NOT NULL DEFAULT 0,   -- 0/1: отсрочку в этом периоде брали
    grace_pending_cut   INTEGER NOT NULL DEFAULT 0    -- долг, секунд: вычтется из следующего периода
)""",))

CLIENT_PAUSE: Final = Table("client_pause", ("""
CREATE TABLE client_pause (
    client_id           INTEGER PRIMARY KEY REFERENCES clients(id),
    pause_active_since  TEXT,                         -- идёт с этого момента; пусто — не идёт
    pause_reserved_days INTEGER NOT NULL DEFAULT 0,   -- на сколько дней вперёд сдвинут конец
    pause_used_days     INTEGER NOT NULL DEFAULT 0,   -- израсходовано за период (только приостановка владельца)
    pause_balance_days  INTEGER NOT NULL DEFAULT 0,   -- счёт дней приостановки
    pause_mode          TEXT,                         -- user | admin_fixed | admin_open
    pause_saved_end     TEXT,                         -- настоящий конец открытой приостановки администратора
    resume_code         TEXT                          -- одноразовый код выхода письмом; пусто вне приостановки
)""",))

CLIENT_PAUSE_HISTORIES: Final = Table("client_pause_histories", ("""
CREATE TABLE client_pause_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    pause_active_since  TEXT,
    pause_reserved_days INTEGER NOT NULL DEFAULT 0,
    pause_used_days     INTEGER NOT NULL DEFAULT 0,
    pause_balance_days  INTEGER NOT NULL DEFAULT 0,
    pause_mode          TEXT,
    pause_saved_end     TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
)""", """
CREATE INDEX idx_h_pause_at ON client_pause_histories(archived_at)""", """
CREATE INDEX idx_h_pause_cli ON client_pause_histories(client_id)"""))

CLIENT_GRACE_HISTORIES: Final = Table("client_grace_histories", ("""
CREATE TABLE client_grace_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    grace_used          INTEGER NOT NULL DEFAULT 0,
    grace_pending_cut   INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
)""", """
CREATE INDEX idx_h_grace_at ON client_grace_histories(archived_at)""", """
CREATE INDEX idx_h_grace_cli ON client_grace_histories(client_id)"""))

CLIENT_SUBSCRIPTION_HISTORIES: Final = Table("client_subscription_histories", ("""
CREATE TABLE client_subscription_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    period_start        TEXT,
    period_end          TEXT,                         -- плановый конец (может не совпадать с моментом закрытия)
    period_kind         TEXT,
    status              TEXT,
    archived_at         TEXT    NOT NULL,             -- фактический момент закрытия
    close_reason        TEXT
)""", """
CREATE INDEX idx_h_sub_at ON client_subscription_histories(archived_at)""", """
CREATE INDEX idx_h_sub_cli ON client_subscription_histories(client_id)"""))

TABLES: Final[tuple[Table, ...]] = (CLIENT_SUBSCRIPTION, CLIENT_GRACE, CLIENT_PAUSE, CLIENT_PAUSE_HISTORIES,
                                    CLIENT_GRACE_HISTORIES, CLIENT_SUBSCRIPTION_HISTORIES)
HISTORIES: Final[tuple[History, ...]] = (History("client_pause_histories", "archived_at"),
                                         History("client_grace_histories", "archived_at"),
                                         History("client_subscription_histories", "archived_at"))

__all__ = ["CLIENT_GRACE", "CLIENT_GRACE_HISTORIES", "CLIENT_PAUSE", "CLIENT_PAUSE_HISTORIES", "CLIENT_SUBSCRIPTION",
           "CLIENT_SUBSCRIPTION_HISTORIES", "HISTORIES", "TABLES"]
