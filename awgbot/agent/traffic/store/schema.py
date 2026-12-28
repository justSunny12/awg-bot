"""schema.py — таблицы модуля traffic: счётчики и предел устройства, расход снятых устройств профиля, квота
профиля, базы дельт опроса, истории пределов и месяцев.

Строки счётчиков (`device_traffic`, `client_traffic`) и квоты (`client_quota`) ленивые: нет строки — нули и предела
нет; строку заводит первая запись модуля. Внешние ключи на `devices` — каскадом: строку счётчиков заводит и
опрос (запись не класса «решение»), а базы опроса уходят вместе с записью устройства. Предел устройства (решение) архивирует и
снимает исполнение порта жизни устройства до снятия записи. Квота — решение: ключ на `clients` без
каскада, её снимает исполнение порта ухода профиля. У историй ключей в базе нет: история переживает то,
о чём она.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

DEVICE_TRAFFIC: Final = Table("device_traffic", ("""
CREATE TABLE device_traffic (
    device_id           INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,   -- байты за месяц, в обе стороны; 0 — предела нет
    traffic_rx_month    INTEGER NOT NULL DEFAULT 0,   -- от устройства
    traffic_tx_month    INTEGER NOT NULL DEFAULT 0,   -- к устройству
    traffic_rx_period   INTEGER NOT NULL DEFAULT 0,
    traffic_tx_period   INTEGER NOT NULL DEFAULT 0,
    rf_rx_month         INTEGER NOT NULL DEFAULT 0,   -- из месячного — через шлюзы
    rf_tx_month         INTEGER NOT NULL DEFAULT 0,
    last_handshake      INTEGER,                      -- unix; пустым не затирается
    slot_left_month     INTEGER NOT NULL DEFAULT 0    -- 0/1: в этом месяце вышло из слота шлюза
)""",))

# расход, оставшийся профилю от его снятых устройств: снятие устройства расход профиля не уменьшает. Снятые шлюзы —
# своим счётом: в счёт и в предел профиля шлюз не идёт и после снятия. Периода у них нет: период профиля — без шлюзов
CLIENT_TRAFFIC: Final = Table("client_traffic", ("""
CREATE TABLE client_traffic (
    client_id           INTEGER PRIMARY KEY REFERENCES clients(id) ON DELETE CASCADE,
    gone_rx_month       INTEGER NOT NULL DEFAULT 0,   -- от устройств
    gone_tx_month       INTEGER NOT NULL DEFAULT 0,   -- к устройствам
    gone_rx_period      INTEGER NOT NULL DEFAULT 0,
    gone_tx_period      INTEGER NOT NULL DEFAULT 0,
    gone_rf_rx_month    INTEGER NOT NULL DEFAULT 0,   -- из месячного — через шлюзы
    gone_rf_tx_month    INTEGER NOT NULL DEFAULT 0,
    gone_gw_rx_month    INTEGER NOT NULL DEFAULT 0,   -- снятые шлюзы: от устройств
    gone_gw_tx_month    INTEGER NOT NULL DEFAULT 0,   -- к устройствам
    gone_gw_rf_rx_month INTEGER NOT NULL DEFAULT 0,   -- из месячного — через шлюзы (после выхода из слота)
    gone_gw_rf_tx_month INTEGER NOT NULL DEFAULT 0
)""",))

CLIENT_QUOTA: Final = Table("client_quota", ("""
CREATE TABLE client_quota (
    client_id           INTEGER PRIMARY KEY REFERENCES clients(id),
    traffic_limit       INTEGER NOT NULL DEFAULT 0,   -- байты за месяц на весь профиль; 0 — предела нет
    bonus_bytes         INTEGER NOT NULL DEFAULT 0,   -- добавка этого месяца
    bonus_granted_month INTEGER NOT NULL DEFAULT 0,   -- 0/1: добавку в этом месяце выдавали
    traffic_notified    TEXT    NOT NULL DEFAULT ''   -- отметки сказанного за месяц через запятую
)""",))

# `public_key` — с какого ключа пира снята база: ключ другой — база нулевая (новый пир после перевыпуска
# ключей); пусто — ключ не известен, база сравнивается как есть
TRAFFIC_SAMPLES: Final = Table("traffic_samples", ("""
CREATE TABLE traffic_samples (
    device_id           INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    last_rx             INTEGER NOT NULL,
    last_tx             INTEGER NOT NULL,
    public_key          TEXT    NOT NULL DEFAULT ''
)""",))

# базы учёта через шлюзы — отдельно от баз опроса: у тех строку рождает опрос пиров, и чужая «первая база»
# с нулями сделала бы всё потребление пира одной дельтой
RF_SAMPLES: Final = Table("rf_samples", ("""
CREATE TABLE rf_samples (
    device_id           INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    last_up             INTEGER NOT NULL,
    last_dn             INTEGER NOT NULL
)""",))

CLIENT_QUOTA_HISTORIES: Final = Table("client_quota_histories", ("""
CREATE TABLE client_quota_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,
    bonus_bytes         INTEGER NOT NULL DEFAULT 0,
    bonus_granted_month INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
)""", """
CREATE INDEX idx_h_quota_at ON client_quota_histories(archived_at)""", """
CREATE INDEX idx_h_quota_cli ON client_quota_histories(client_id)"""))

# снимок предела устройства до изменения и при снятии устройства
DEVICE_QUOTA_HISTORIES: Final = Table("device_quota_histories", ("""
CREATE TABLE device_quota_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
)""", """
CREATE INDEX idx_h_dquota_at ON device_quota_histories(archived_at)""", """
CREATE INDEX idx_h_dquota_dev ON device_quota_histories(device_id)"""))

# помесячное потребление: снимок перед месячным сбросом; `device_id` пуст — снятые устройства профиля одной строкой,
# его снятые шлюзы — второй
TRAFFIC_MONTHLY: Final = Table("traffic_monthly", ("""
CREATE TABLE traffic_monthly (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER,
    client_id           INTEGER,
    month               TEXT    NOT NULL,             -- 'YYYY-MM' закрытого месяца
    rx                  INTEGER NOT NULL DEFAULT 0,
    tx                  INTEGER NOT NULL DEFAULT 0,
    rf_rx               INTEGER NOT NULL DEFAULT 0,
    rf_tx               INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL
)""", """
CREATE INDEX idx_tm_at ON traffic_monthly(archived_at)""", """
CREATE INDEX idx_tm_dev_month ON traffic_monthly(device_id, month)""", """
CREATE INDEX idx_tm_cli ON traffic_monthly(client_id)"""))

# итог трафика сервера через шлюзы за месяц (по устройствам — `traffic_monthly.rf_*`)
SERVER_TRAFFIC_MONTHLY: Final = Table("server_traffic_monthly", ("""
CREATE TABLE server_traffic_monthly (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    month               TEXT    NOT NULL,
    rf_rx               INTEGER NOT NULL DEFAULT 0,
    rf_tx               INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL
)""",))

TABLES: Final[tuple[Table, ...]] = (DEVICE_TRAFFIC, CLIENT_TRAFFIC, CLIENT_QUOTA, TRAFFIC_SAMPLES, RF_SAMPLES,
                                    CLIENT_QUOTA_HISTORIES, DEVICE_QUOTA_HISTORIES, TRAFFIC_MONTHLY,
                                    SERVER_TRAFFIC_MONTHLY)
HISTORIES: Final[tuple[History, ...]] = (History("client_quota_histories", "archived_at"),
                                         History("device_quota_histories", "archived_at"),
                                         History("traffic_monthly", "archived_at"),
                                         History("server_traffic_monthly", "archived_at"))

__all__ = ["CLIENT_QUOTA", "CLIENT_QUOTA_HISTORIES", "CLIENT_TRAFFIC", "DEVICE_QUOTA_HISTORIES", "DEVICE_TRAFFIC",
           "HISTORIES", "RF_SAMPLES", "SERVER_TRAFFIC_MONTHLY", "TABLES", "TRAFFIC_MONTHLY", "TRAFFIC_SAMPLES"]
