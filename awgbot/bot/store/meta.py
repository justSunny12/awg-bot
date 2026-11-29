"""Служебные отметки процесса бота: последний известный пояс показа и отпечаток показа профиля.

Пояс помнится, чтобы показ не ждал агента после перезапуска бота; отпечаток — чтобы не звать Telegram,
когда имя и описания профиля бота не менялись.
"""
from __future__ import annotations

from .db import Db

ZONE = "zone"
DISPLAY = "display"


def _get(db: Db, key: str) -> str | None:
    with db.read() as cur:
        row = cur.execute("SELECT value FROM ui_meta WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row else None


def _put(db: Db, key: str, value: str) -> None:
    with db.tx() as cur:
        cur.execute("INSERT INTO ui_meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def zone(db: Db) -> str | None:
    """Последний известный пояс показа (имя пояса); None — ещё не узнавали."""
    return _get(db, ZONE)


def set_zone(db: Db, name: str) -> None:
    _put(db, ZONE, name)


def display_print(db: Db) -> str | None:
    """Отпечаток показанного профиля бота; None — профиль ещё не показывали."""
    return _get(db, DISPLAY)


def set_display_print(db: Db, value: str) -> None:
    _put(db, DISPLAY, value)
