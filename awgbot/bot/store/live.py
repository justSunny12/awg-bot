"""Живые сообщения: ключ события в чате → сообщение, которое правят строки этого ключа (ход набора обновлений,
подключение шлюза, вопросы шлюза).

Запись живёт в базе, а не в памяти: новый процесс бота правит то же сообщение, что начал прежний. Снимает её
строка, закрывающая ключ; ход, до закрытия не дошедший, оставил бы запись навсегда — поэтому записей не больше
`CAP`, вытесняются давние по моменту привязки, а запись хода обновления, вернувшуюся со снимком данных, снимает старт
бота (`bot/fleet/leftover.py`).
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from .db import Db

# как у истории меню: потолок, а не срок — у хода нет предела длительности
CAP: Final = 200


def of(db: Db, key: str, chat: int) -> int | None:
    """Сообщение ключа в чате; None — записи нет."""
    with db.read() as cur:
        row = cur.execute("SELECT message FROM ui_live WHERE key = ? AND chat = ?", (key, chat)).fetchone()
    return int(row[0]) if row else None


def bind(db: Db, key: str, chat: int, message: int, at: str) -> None:
    """Привязать сообщение к ключу в чате (прежняя привязка заменяется и становится самой свежей); сверх
    потолка вытесняются давние."""
    with db.tx() as cur:
        cur.execute("INSERT OR REPLACE INTO ui_live (key, chat, message, at) VALUES (?, ?, ?, ?)",
                    (key, chat, message, at))
        cur.execute("DELETE FROM ui_live WHERE rowid NOT IN (SELECT rowid FROM ui_live ORDER BY rowid DESC LIMIT ?)",
                    (CAP,))


def unbind(db: Db, key: str, chat: int) -> None:
    """Снять запись ключа в чате: ключ закрыт."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_live WHERE key = ? AND chat = ?", (key, chat))


def held(db: Db, kind: str) -> list[tuple[str, int, int]]:
    """Записи ключей вида `kind`: (ключ, чат, сообщение)."""
    with db.read() as cur:
        return [(str(r[0]), int(r[1]), int(r[2])) for r in cur.execute(
            "SELECT key, chat, message FROM ui_live WHERE substr(key, 1, ?) = ? ORDER BY rowid", (len(kind) + 1, f"{kind}:"))]


def drop(db: Db, rows: Sequence[tuple[str, int, int]]) -> None:
    """Снять записи ровно такими, какими их отдал `held`: перепривязанная с тех пор остаётся."""
    with db.tx() as cur:
        cur.executemany("DELETE FROM ui_live WHERE key = ? AND chat = ? AND message = ?", rows)


def count(db: Db) -> int:
    with db.read() as cur:
        return int(cur.execute("SELECT COUNT(*) FROM ui_live").fetchone()[0])


__all__ = ["CAP", "bind", "count", "drop", "held", "of", "unbind"]
