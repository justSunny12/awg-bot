"""schema.py — таблица модуля peers: интерфейсы сервера, заведённые сверх основного.

Основной интерфейс — настройка установки (`app.awg.interface`); строка здесь — интерфейс окна
переезда (`moving`), а с финала переезда до перезапуска службы — и новый основной (`main`): прежний
основной на это время становится строкой окна, чтобы его можно было погасить. Пиров здесь нет: они —
модель службы хоста.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import History, Table

PEER_IFACE: Final = Table("peer_iface", ("""
CREATE TABLE peer_iface (
    name           TEXT PRIMARY KEY,             -- имя интерфейса
    role           TEXT NOT NULL CHECK (role IN ('main', 'moving')),
    subnet_prefix  TEXT NOT NULL,                -- первые три октета подсети: «10.8.2»
    defined_at     TEXT NOT NULL
)""",))

TABLES: Final[tuple[Table, ...]] = (PEER_IFACE,)
HISTORIES: Final[tuple[History, ...]] = ()

__all__ = ["HISTORIES", "PEER_IFACE", "TABLES"]
