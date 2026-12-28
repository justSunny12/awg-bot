"""Служебные отметки процесса бота: последний известный пояс показа, признак вкладки «🛰», настройка «↑ и ↓ у трафика»,
отпечаток показа профиля, обещание перезапуска и момент последнего окна итогов обновления.

Признак вкладки «🛰» (есть шлюз или доступ через шлюзы развёрнут) — для панели под экраном администратора: спрашивать
агента на каждый показ нельзя, поэтому он помнится, как пояс; устаревший вреда не делает. Пояс помнится, чтобы показ не ждал агента после перезапуска бота; отпечаток — чтобы не звать Telegram,
когда имя и описания профиля бота не менялись. «↑ и ↓ у трафика» — настройка показа администратору, её владелец —
бот: агенту она не нужна, в резервную копию не едет; не задана — выключена. Обещание перезапуска — сообщение
«бот перезапускается», которое бот правит, когда агент вернулся; одно: новое заменяет прежнее, забирается один раз.
Момент окна итогов — отметка каждого чата у `report`.
"""
from __future__ import annotations

from .db import Db

ZONE = "zone"
GATEWAYS = "gateways"
ARROWS = "arrows"
DISPLAY = "display"
RESTART = "restart"
REPORT = "report"            # приставка: ключ отметки — `report:<чат>`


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


def gateways(db: Db) -> bool:
    """Последнее известное: есть ли в панели «🛰». Ещё не узнавали — нет."""
    return _get(db, GATEWAYS) == "1"


def set_gateways(db: Db, present: bool) -> None:
    _put(db, GATEWAYS, "1" if present else "0")


def arrows(db: Db) -> bool:
    """Показывать ли администратору ↑ и ↓ у трафика. Не задано — нет."""
    return _get(db, ARROWS) == "1"


def set_arrows(db: Db, on: bool) -> None:
    _put(db, ARROWS, "1" if on else "0")


def display_print(db: Db) -> str | None:
    """Отпечаток показанного профиля бота; None — профиль ещё не показывали."""
    return _get(db, DISPLAY)


def set_display_print(db: Db, value: str) -> None:
    _put(db, DISPLAY, value)


def set_restart(db: Db, chat: int, message: int) -> None:
    """Запомнить обещание перезапуска на сообщении `message` чата `chat`; прежнее забывается."""
    _put(db, RESTART, f"{int(chat)}:{int(message)}")


def drop_restart(db: Db, chat: int, message: int) -> None:
    """Забыть обещание, если оно на этом сообщении; чужое не трогается."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_meta WHERE key = ? AND value = ?", (RESTART, f"{int(chat)}:{int(message)}"))


def pop_restart(db: Db) -> tuple[int, int] | None:
    """Забрать обещание (чат, сообщение) одной транзакцией; нет или не разобрать — None. Одноразово: следующий
    возврат агента не должен переписывать давно исполненное сообщение."""
    with db.tx() as cur:
        row = cur.execute("SELECT value FROM ui_meta WHERE key = ?", (RESTART,)).fetchone()
        if row is None:
            return None
        cur.execute("DELETE FROM ui_meta WHERE key = ?", (RESTART,))
    chat, _, message = str(row[0]).partition(":")
    try:
        return int(chat), int(message)
    except ValueError:
        return None
