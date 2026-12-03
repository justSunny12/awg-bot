"""Служебные сообщения чата: ссылка, QR, файл, инструкция, приглашение к вводу.

Они убираются при возврате в меню, поэтому их номера запоминаются при выдаче.
"""
from __future__ import annotations

from .db import Db


def add(db: Db, chat: int, message: int) -> None:
    """Запомнить выданное служебное сообщение; повтор — без второй строки."""
    with db.tx() as cur:
        cur.execute("INSERT OR IGNORE INTO ui_content (chat_id, message_id) VALUES (?, ?)", (chat, message))


def remove(db: Db, chat: int, message: int) -> None:
    """Забыть одно: приглашение к вводу снова стало живым экраном, и уборка при возврате в меню
    не должна его снести."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message))


def take(db: Db, chat: int, message: int) -> bool:
    """Забыть одно и сказать, было ли оно на учёте, — одной транзакцией: выданное, которое уходит при показе
    нового меню, удаляется, а не гаснет, и решить это можно только по учёту."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message))
        return cur.rowcount > 0


def pop(db: Db, chat: int) -> list[int]:
    """Забрать служебные сообщения чата (в порядке выдачи) и очистить список одной транзакцией."""
    with db.tx() as cur:
        ids = [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_content WHERE chat_id = ? ORDER BY rowid", (chat,))]
        cur.execute("DELETE FROM ui_content WHERE chat_id = ?", (chat,))
    return ids
