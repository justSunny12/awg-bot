"""Служебные сообщения чата: ссылка, QR, файл, инструкция, приглашение к вводу.

Они убираются при возврате в меню, поэтому их номера запоминаются при выдаче. Отметка `issued` — у сообщения
с ключом (ссылка, QR, файл конфигурации): уходя из живого меню, оно удаляется, а прочее служебное (приглашение к
вводу, вопрос диалога) гаснет и ждёт уборки, как всякое меню.

Запомнить и забрать всё — по месту (`Place`), забыть одно — по номеру сообщения в чате. Таблица держит пока только чат.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from awgbot.bot.place import Place

from .db import Db


def put(cur: sqlite3.Cursor, chat: int, message: int, issued: int) -> None:
    """`add` внутри чужой транзакции."""
    cur.execute("INSERT INTO ui_content (chat_id, message_id, issued) VALUES (?, ?, ?) "
                "ON CONFLICT (chat_id, message_id) DO UPDATE SET issued = MAX(issued, excluded.issued)",
                (chat, message, int(issued)))


def ask(cur: sqlite3.Cursor, chat: int, message: int) -> None:
    """Приглашение к вводу — на учёт внутри чужой транзакции; уже на учёте — без записи."""
    if not cur.execute("SELECT 1 FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message)).fetchone():
        put(cur, chat, message, 0)


def take(cur: sqlite3.Cursor, chat: int, upto: int) -> list[int]:
    """`take_keys` внутри чужой транзакции; выданного нет — без записи."""
    ids = [int(r[0]) for r in cur.execute(
        "SELECT message_id FROM ui_content WHERE chat_id = ? AND issued > 0 AND message_id <= ? ORDER BY rowid",
        (chat, upto))]
    if ids:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND issued > 0 AND message_id <= ?", (chat, upto))
    return ids


def forget(cur: sqlite3.Cursor, chat: int, message: int) -> None:
    """`remove` внутри чужой транзакции; на учёте его нет — без записи."""
    if cur.execute("SELECT 1 FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message)).fetchone():
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message))


def release(cur: sqlite3.Cursor, chat: int, message: int) -> list[int]:
    """Сообщение `message` перестаёт быть служебным (стало экраном или уходит из чата) внутри чужой транзакции:
    выданное не позже его забрано, его учёт снят. Ответ — номера забранного выданного, кроме самого `message`."""
    keys = [k for k in take(cur, chat, message) if k != message]
    forget(cur, chat, message)
    return keys


def add(db: Db, place: Place, message: int, *, issued: int = 0) -> None:
    """Запомнить служебное сообщение; повтор — без второй строки. `issued` — у выданного (ключ, код приглашения)
    момент выдачи, секунды; отметка не снимается."""
    with db.tx() as cur:
        put(cur, place.chat, message, issued)


def remove(db: Db, chat: int, message: int) -> None:
    """Забыть одно: приглашение к вводу снова стало живым экраном, и уборка при возврате в меню
    не должна его снести."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ? AND message_id = ?", (chat, message))


def asked(db: Db, place: Place, message: int) -> bool:
    """Сообщение на учёте как приглашение к вводу (служебное, не выданное)."""
    with db.read() as cur:
        return cur.execute("SELECT 1 FROM ui_content WHERE chat_id = ? AND message_id = ? AND issued = 0",
                           (place.chat, message)).fetchone() is not None


def put_back(db: Db, place: Place, messages: Iterable[int]) -> None:
    """Снова на учёт — снятое с него, но не удалённое из чата: выданным с давним моментом. Его уберёт следующий экран, а
    не будет экрана — ближайшая ночь (`bot/issued.py`): ключ не остаётся в чате, никем не помнимый."""
    with db.tx() as cur:
        for message in messages:
            put(cur, place.chat, message, 1)


def take_keys(db: Db, place: Place, upto: int) -> list[int]:
    """Забыть выданное не позже сообщения `upto`, вместе с ним, и вернуть номера — одной транзакцией: выданное,
    пришедшее между чтением и снятием, не остаётся в чате мимо учёта. Выданного нет — без записи. Номера
    сообщений чата растут: присланное после `upto` остаётся на учёте."""
    with db.lazy() as cur:
        return take(cur, place.chat, upto)


def leave(db: Db, place: Place, message: int, *, asked: bool = False) -> list[int]:
    """`release` одной транзакцией; менять нечего — без записи. `asked` — новый экран сообщения — приглашение к
    вводу: той же транзакцией оно снова служебное."""
    with db.lazy() as cur:
        keys = release(cur, place.chat, message)
        if asked:
            ask(cur, place.chat, message)
        return keys


def issued(db: Db, until: int) -> list[tuple[int, int]]:
    """Выданное не позже момента `until` (секунды) и всё ещё на учёте: (чат, сообщение), все чаты."""
    with db.read() as cur:
        return [(int(r[0]), int(r[1])) for r in cur.execute(
            "SELECT chat_id, message_id FROM ui_content WHERE issued > 0 AND issued <= ? ORDER BY rowid", (int(until),))]


def drain(cur: sqlite3.Cursor, chat: int) -> list[int]:
    """`pop` внутри чужой транзакции; служебных нет — без записи."""
    ids = [int(r[0]) for r in cur.execute(
        "SELECT message_id FROM ui_content WHERE chat_id = ? ORDER BY rowid", (chat,))]
    if ids:
        cur.execute("DELETE FROM ui_content WHERE chat_id = ?", (chat,))
    return ids


def pop(db: Db, place: Place) -> list[int]:
    """Забрать служебные сообщения чата (в порядке выдачи) и очистить список одной транзакцией."""
    with db.lazy() as cur:
        return drain(cur, place.chat)
