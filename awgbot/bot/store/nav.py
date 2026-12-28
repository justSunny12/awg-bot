"""Живое меню и история меню.

Место (`Place`) называют вопросы «какое меню живое» и «что было в истории»; снятие по номеру сообщения — чат. Таблицы
держат пока только чат: вкладок у бота нет, и место с вкладкой отвечает то же, что общая.

Живое меню — одно на чат: новое гасит прежнее, поэтому «сделать живым» возвращает прежнее (его кнопки
снимает показ). История — все меню чата, а не только последнее: `/start` убирает все прошлые, включая
те, с которых кнопки уже сняты, — иначе после нескольких сессий чат превращается в стопку мёртвых панелей.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from awgbot.bot.place import Place

from .db import Db

# старше Telegram всё равно не даст удалить, а хранить бесконечно незачем
HISTORY_CAP = 30


def read(cur: sqlite3.Cursor, chat: int) -> int | None:
    """Живое меню чата внутри чужой транзакции."""
    row = cur.execute("SELECT message_id FROM ui_nav WHERE chat_id = ?", (chat,)).fetchone()
    return int(row[0]) if row else None


def point(cur: sqlite3.Cursor, chat: int, message: int) -> None:
    """Живое меню — `message`, внутри чужой транзакции; история не трогается."""
    cur.execute("INSERT INTO ui_nav (chat_id, message_id) VALUES (?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET message_id = excluded.message_id", (chat, message))


def clear(cur: sqlite3.Cursor, chat: int) -> None:
    """Живого меню у чата нет, внутри чужой транзакции; история не трогается."""
    cur.execute("DELETE FROM ui_nav WHERE chat_id = ?", (chat,))


def remember(cur: sqlite3.Cursor, chat: int, message: int) -> None:
    """Дописать меню в историю внутри чужой транзакции: уже бывшее не переставляется, старше `HISTORY_CAP` — прочь."""
    cur.execute("INSERT OR IGNORE INTO ui_nav_history (chat_id, message_id) VALUES (?, ?)", (chat, message))
    cur.execute("DELETE FROM ui_nav_history WHERE chat_id = ? AND rowid NOT IN "
                "(SELECT rowid FROM ui_nav_history WHERE chat_id = ? ORDER BY rowid DESC LIMIT ?)",
                (chat, chat, HISTORY_CAP))


def live(db: Db, place: Place) -> int | None:
    """Живое меню чата; None — его нет."""
    with db.read() as cur:
        return read(cur, place.chat)


def touch(db: Db, place: Place, message: int) -> int | None:
    """Сделать сообщение живым меню и дописать его в историю одной транзакцией; вернуть прежнее живое.

    Прежнее читается под тем же замком, что и запись: два показа в один чат одновременно называют
    каждый своё прежнее, и живым остаётся последнее. Уже бывшее в истории сообщение не переставляется."""
    with db.tx() as cur:
        prev = read(cur, place.chat)
        if prev != message:
            point(cur, place.chat, message)
        remember(cur, place.chat, message)
    return prev


def set_live(db: Db, place: Place, message: int | None) -> None:
    """Назначить живое меню, не трогая историю; None — живого меню у чата больше нет."""
    with db.tx() as cur:
        if message is None:
            clear(cur, place.chat)
        else:
            point(cur, place.chat, message)


def forget(db: Db, place: Place, deleted: Iterable[int]) -> None:
    """Живое меню среди удалённых `deleted` — указатель прочь; иначе — без записи. Чтение и снятие — одной
    транзакцией: указатель, ставший другим между ними, не снимается."""
    gone = {int(i) for i in deleted}
    with db.lazy() as cur:
        if read(cur, place.chat) in gone:
            clear(cur, place.chat)


def drop_live(db: Db, chat: int, message: int) -> None:
    """Сообщения больше нет: было живым меню — указатель прочь; живое другое — остаётся."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_nav WHERE chat_id = ? AND message_id = ?", (chat, message))


def _take_history(cur: sqlite3.Cursor, chat: int) -> list[int]:
    ids = [int(r[0]) for r in cur.execute(
        "SELECT message_id FROM ui_nav_history WHERE chat_id = ? ORDER BY rowid", (chat,))]
    if ids:
        cur.execute("DELETE FROM ui_nav_history WHERE chat_id = ?", (chat,))
    return ids


def pop_history(db: Db, place: Place) -> list[int]:
    """Забрать историю меню чата (от старых к новым) и очистить её одной транзакцией."""
    with db.lazy() as cur:
        return _take_history(cur, place.chat)


def purge(db: Db, place: Place) -> tuple[list[int], int | None]:
    """`/start`: забрать историю меню чата (от старых к новым) и назвать живое меню — одной транзакцией; истории
    нет — без записи. Указатель остаётся: его снимает вызывающий, когда живое меню ушло из чата, — иначе сбой между
    ними оставил бы в чате меню с кнопками, о котором хранилище уже не знает."""
    with db.lazy() as cur:
        return _take_history(cur, place.chat), read(cur, place.chat)
