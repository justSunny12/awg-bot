"""Служебные сообщения чата: ссылка, QR, файл, инструкция, приглашение к вводу.

Они убираются при возврате в меню, поэтому их номера запоминаются при выдаче. Отметка `issued` — у сообщения
с ключом (ссылка, QR, файл конфигурации): уходя из живого меню, оно удаляется, а прочее служебное (приглашение к
вводу, вопрос диалога) гаснет и ждёт уборки, как всякое меню.

Запомнить и забрать всё — по месту (`Place`), забыть одно — по номеру сообщения в чате. Таблица держит пока только чат.
"""
from __future__ import annotations

from awgbot.bot.place import Place

from .db import Db


def add(db: Db, place: Place, message: int, *, issued: int = 0) -> None:
    """Запомнить служебное сообщение; повтор — без второй строки. `issued` — у выданного (ключ, код приглашения)
    момент выдачи, секунды; отметка не снимается."""
    with db.tx() as cur:
        cur.execute("INSERT INTO ui_content (chat_id, message_id, issued) VALUES (?, ?, ?) "
                    "ON CONFLICT (chat_id, message_id) DO UPDATE SET issued = MAX(issued, excluded.issued)",
                    (place.chat, message, int(issued)))


def remove(db: Db, chat: int, message: int) -> None:
    """Забыть одно: приглашение к вводу снова стало живым экраном, и уборка при возврате в меню
    не должна его снести."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message))


def take_keys(db: Db, place: Place, upto: int) -> list[int]:
    """Забыть выданное не позже сообщения `upto`, вместе с ним, и вернуть номера — одной транзакцией. Номера
    сообщений чата растут: присланное после `upto` остаётся на учёте."""
    with db.tx() as cur:
        ids = [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_content WHERE chat_id = ? AND issued > 0 AND message_id <= ? ORDER BY rowid",
            (place.chat, upto))]
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND issued > 0 AND message_id <= ?", (place.chat, upto))
    return ids


def issued(db: Db, until: int) -> list[tuple[int, int]]:
    """Выданное не позже момента `until` (секунды) и всё ещё на учёте: (чат, сообщение), все чаты."""
    with db.read() as cur:
        return [(int(r[0]), int(r[1])) for r in cur.execute(
            "SELECT chat_id, message_id FROM ui_content WHERE issued > 0 AND issued <= ? ORDER BY rowid", (int(until),))]


def pop(db: Db, place: Place) -> list[int]:
    """Забрать служебные сообщения чата (в порядке выдачи) и очистить список одной транзакцией."""
    with db.tx() as cur:
        ids = [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_content WHERE chat_id = ? ORDER BY rowid", (place.chat,))]
        cur.execute("DELETE FROM ui_content WHERE chat_id = ?", (place.chat,))
    return ids
