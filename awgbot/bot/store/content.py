"""Служебные сообщения чата: ссылка, QR, файл, инструкция, приглашение к вводу.

Они убираются при возврате в меню, поэтому их номера запоминаются при выдаче. Отметка `issued` — у сообщения
с ключом (ссылка, QR, файл конфигурации): уходя из живого меню, оно удаляется, а прочее служебное (приглашение к
вводу, вопрос диалога) гаснет и ждёт уборки, как всякое меню.

Запомнить и забрать всё — по месту (`Place`), забыть одно — по номеру сообщения в чате. Таблица держит пока только чат.
"""
from __future__ import annotations

from awgbot.bot.place import Place

from .db import Db


def add(db: Db, place: Place, message: int, *, issued: bool = False) -> None:
    """Запомнить служебное сообщение; повтор — без второй строки, отметка выданного ключа не снимается."""
    with db.tx() as cur:
        cur.execute("INSERT INTO ui_content (chat_id, message_id, issued) VALUES (?, ?, ?) "
                    "ON CONFLICT (chat_id, message_id) DO UPDATE SET issued = MAX(issued, excluded.issued)",
                    (place.chat, message, int(issued)))


def remove(db: Db, chat: int, message: int) -> None:
    """Забыть одно: приглашение к вводу снова стало живым экраном, и уборка при возврате в меню
    не должна его снести."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message))


def take(db: Db, chat: int, message: int) -> bool:
    """Забыть одно, если это выданный ключ, и сказать, был ли, — одной транзакцией: ключ, который уходит при показе
    нового меню, удаляется, а не гаснет, и решить это можно только по учёту. Прочее служебное остаётся на учёте:
    оно гаснет и уходит уборкой при возврате в меню."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ? AND issued = 1", (chat, message))
        return cur.rowcount > 0


def take_keys(db: Db, place: Place, before: int) -> list[int]:
    """Забыть выданные ключи, пришедшие раньше сообщения `before`, и вернуть их номера — одной транзакцией. Номера
    сообщений чата растут: ключ, присланный после `before`, остаётся на учёте."""
    with db.tx() as cur:
        ids = [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_content WHERE chat_id = ? AND issued = 1 AND message_id < ? ORDER BY rowid",
            (place.chat, before))]
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND issued = 1 AND message_id < ?", (place.chat, before))
    return ids


def pop(db: Db, place: Place) -> list[int]:
    """Забрать служебные сообщения чата (в порядке выдачи) и очистить список одной транзакцией."""
    with db.tx() as cur:
        ids = [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_content WHERE chat_id = ? ORDER BY rowid", (place.chat,))]
        cur.execute("DELETE FROM ui_content WHERE chat_id = ?", (place.chat,))
    return ids
