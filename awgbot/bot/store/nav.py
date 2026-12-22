"""Живое меню чата и история меню.

Живое меню — одно на чат: новое гасит прежнее, поэтому «сделать живым» возвращает прежнее (его кнопки
снимает показ). История — все меню чата, а не только последнее: `/start` убирает все прошлые, включая
те, с которых кнопки уже сняты, — иначе после нескольких сессий чат превращается в стопку мёртвых панелей.
"""
from __future__ import annotations

from .db import Db

# старше Telegram всё равно не даст удалить, а хранить бесконечно незачем
HISTORY_CAP = 30


def live(db: Db, chat: int) -> int | None:
    """Живое меню чата; None — его нет."""
    with db.read() as cur:
        row = cur.execute("SELECT message_id FROM ui_nav WHERE chat_id = ?", (chat,)).fetchone()
    return int(row[0]) if row else None


def touch(db: Db, chat: int, message: int) -> int | None:
    """Сделать сообщение живым меню и дописать его в историю одной транзакцией; вернуть прежнее живое.

    Прежнее читается под тем же замком, что и запись: два показа в один чат одновременно называют
    каждый своё прежнее, и живым остаётся последнее. Уже бывшее в истории сообщение не переставляется."""
    with db.tx() as cur:
        row = cur.execute("SELECT message_id FROM ui_nav WHERE chat_id = ?", (chat,)).fetchone()
        prev = int(row[0]) if row else None
        if prev != message:
            cur.execute("INSERT INTO ui_nav (chat_id, message_id) VALUES (?, ?) "
                        "ON CONFLICT(chat_id) DO UPDATE SET message_id = excluded.message_id", (chat, message))
        cur.execute("INSERT OR IGNORE INTO ui_nav_history (chat_id, message_id) VALUES (?, ?)", (chat, message))
        cur.execute("DELETE FROM ui_nav_history WHERE chat_id = ? AND rowid NOT IN "
                    "(SELECT rowid FROM ui_nav_history WHERE chat_id = ? ORDER BY rowid DESC LIMIT ?)",
                    (chat, chat, HISTORY_CAP))
    return prev


def set_live(db: Db, chat: int, message: int | None) -> None:
    """Назначить живое меню, не трогая историю; None — живого меню у чата больше нет."""
    with db.tx() as cur:
        if message is None:
            cur.execute("DELETE FROM ui_nav WHERE chat_id = ?", (chat,))
        else:
            cur.execute("INSERT INTO ui_nav (chat_id, message_id) VALUES (?, ?) "
                        "ON CONFLICT(chat_id) DO UPDATE SET message_id = excluded.message_id", (chat, message))


def drop_live(db: Db, chat: int, message: int) -> None:
    """Сообщения больше нет: было живым меню — указатель прочь; живое другое — остаётся."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_nav WHERE chat_id = ? AND message_id = ?", (chat, message))


def pop_history(db: Db, chat: int) -> list[int]:
    """Забрать историю меню чата (от старых к новым) и очистить её одной транзакцией."""
    with db.tx() as cur:
        ids = [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_nav_history WHERE chat_id = ? ORDER BY rowid", (chat,))]
        cur.execute("DELETE FROM ui_nav_history WHERE chat_id = ?", (chat,))
    return ids
