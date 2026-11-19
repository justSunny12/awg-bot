"""schema.py — таблица модуля slots: строки слотов шлюзов (`gateways`).

Своих таблиц у частей модуля нет: всё прочее состояние слотов — ключи `st_slots` (`state.py`).

Ссылка на устройство — без каскада: строку слота по уходящей записи устройства убирает (или переводит на
остающуюся запись пары) исполнение порта `devices.Lifecycle.device_leaving` этого модуля в транзакции записи
устройства; оставшаяся ссылка — сторож порядка, а не удаление. Уникальны устройство, имя линка, его порт и /30;
предпочтительный слот — не больше одного (частичный уникальный индекс: снять отметку со всех и поставить одному —
одной транзакцией, двух не бывает даже на миг).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

GATEWAYS: Final = Table("gateways", ("""
CREATE TABLE gateways (
    id          INTEGER PRIMARY KEY,                      -- номер слота: 1, 2 …
    device_id   INTEGER NOT NULL UNIQUE REFERENCES devices(id),   -- аплинк шлюза — устройство администратора
    link_if     TEXT    NOT NULL UNIQUE,                  -- имя интерфейса линка
    link_port   INTEGER NOT NULL UNIQUE,
    link_cidr   TEXT    NOT NULL UNIQUE,                  -- /30 линка
    preferred   INTEGER NOT NULL DEFAULT 0,               -- 0/1: берёт трафик при холодном старте
    lan_subnets TEXT    NOT NULL DEFAULT '',              -- локальные подсети за шлюзом, через пробел
    label       TEXT    NOT NULL DEFAULT '',              -- подпись места
    lan_mode    INTEGER NOT NULL DEFAULT 0,               -- 0/1: VPN-транзит («за шлюзом — без VPN»)
    created_at  TEXT    NOT NULL
)""", """
CREATE UNIQUE INDEX gateways_preferred ON gateways(preferred) WHERE preferred = 1"""))

TABLES: Final[tuple[Table, ...]] = (GATEWAYS,)
HISTORIES: Final[tuple[History, ...]] = ()

__all__ = ["GATEWAYS", "HISTORIES", "TABLES"]
