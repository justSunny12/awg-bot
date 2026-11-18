"""schema.py — таблицы модуля devices: записи устройств и их снимки при снятии.

Владелец и держатель — профили (`clients`) без каскада: свои устройства профиля сценарий снимает до
строки профиля, держателя с устройств уходящего профиля снимает исполнение `users.Dependents` у этого
модуля — оставшаяся ссылка держит строку профиля. Строки соседей по устройству (причины, предел,
доступ через шлюзы, слот) убирают их исполнения `Lifecycle`; местные строки соседей и строка
счётчиков, которую завёл опрос, уходят каскадом своих ключей.

Пара переезда — две записи одного устройства: у второй `twin_of` — номер первой. Ключа в базе у
`twin_of` нет: висячая ссылка (первой записи уже нет) читается как «пары нет», а не роняет запись.
Двойник у записи один (частичный уникальный индекс).

Интерфейс записи: пусто — основной (его имя может смениться), иначе — имя интерфейса окна переезда.
У истории ключей нет: снимок переживает свою запись.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

DEVICES: Final = Table("devices", ("""
CREATE TABLE devices (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id        INTEGER NOT NULL REFERENCES clients(id),    -- владелец: место, подписка, трафик
    name             TEXT    NOT NULL,           -- пусто — назовёт показ (карантин, первое устройство администратора)
    private_key      TEXT,                       -- NULL — ключа у сервера нет (пир карантина): конфиг не выдаётся
    public_key       TEXT    NOT NULL UNIQUE,
    preshared_key    TEXT    NOT NULL,
    address          TEXT    NOT NULL UNIQUE,    -- выдача адреса: уникальность — последний сторож
    iface            TEXT    NOT NULL DEFAULT '',
    is_gateway       INTEGER NOT NULL DEFAULT 0, -- стоит в слоте шлюза (пишет модуль слотов)
    twin_of          INTEGER,                    -- двойник переезда: номер первой записи пары
    created_at       TEXT    NOT NULL,
    holder_client_id INTEGER REFERENCES clients(id)              -- держатель; NULL — у владельца
)""", """
CREATE INDEX devices_client ON devices(client_id)""", """
CREATE INDEX devices_holder ON devices(holder_client_id) WHERE holder_client_id IS NOT NULL""", """
CREATE UNIQUE INDEX devices_twin ON devices(twin_of) WHERE twin_of IS NOT NULL"""))

DEVICES_HISTORIES: Final = Table("devices_histories", ("""
CREATE TABLE devices_histories (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id    INTEGER NOT NULL,
    client_id    INTEGER,                        -- владелец на момент снятия
    name         TEXT,
    public_key   TEXT,
    address      TEXT,
    created_at   TEXT,
    archived_at  TEXT    NOT NULL,
    close_reason TEXT
)""", """
CREATE INDEX devices_histories_at ON devices_histories(archived_at)""", """
CREATE INDEX devices_histories_address ON devices_histories(address)"""))

DEVICE_FRIEND_HISTORIES: Final = Table("device_friend_histories", ("""
CREATE TABLE device_friend_histories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id     INTEGER NOT NULL,
    client_id     INTEGER,                       -- владелец на момент снятия
    who           TEXT,                          -- кому передавали: привязка словом (`telegram:<номер>`), если известна
    friend_status TEXT,                          -- `pending` — код не предъявлен; `active` — держатель был
    archived_at   TEXT    NOT NULL,
    close_reason  TEXT
)""", """
CREATE INDEX device_friend_histories_at ON device_friend_histories(archived_at)""", """
CREATE INDEX device_friend_histories_device ON device_friend_histories(device_id)"""))

TABLES: Final[tuple[Table, ...]] = (DEVICES, DEVICES_HISTORIES, DEVICE_FRIEND_HISTORIES)
HISTORIES: Final[tuple[History, ...]] = (History("devices_histories", "archived_at"),
                                         History("device_friend_histories", "archived_at"))

__all__ = ["DEVICES", "DEVICES_HISTORIES", "DEVICE_FRIEND_HISTORIES", "HISTORIES", "TABLES"]
