"""Часть интерфейса в резервной копии (файл копии `state/ui.json`): снимок следов интерфейса из `ui.db` и их приём.

Формат — вид базы (`schema.KIND`): следы интерфейса одного формата и в базе, и в копии. Состав — перечень
разрешённого (`TABLES` и отметки окон итогов), а не «всё, кроме»: новая таблица базы в часть сама не попадает,
пока её не назовут здесь. Едут: номер своего бота; живое меню, история меню и служебные сообщения чатов; записи
живых сообщений; окна итогов обновления вместе с отметкой момента каждого чата (без неё запоздалый итог на новом
хосте оставил бы вторую живую «В меню»). Не едут: обещание перезапуска (его исполняет процесс, который его дал),
журнал отправленного (строки очереди того агента, а не этого), ожидания ответа действия (только в памяти), пояс и
отпечаток показа (их узнают заново), снимки списков и записи сообщений (следы интерфейса, а не данные).

Принимается только часть своего бота: номера сообщений чужого бота в том же чате совпадают со своими, и `/start`
удалил бы свои сообщения по чужим номерам. Своя часть заменяет названное одной транзакцией (как копия заменяла
таблицу интерфейса); отпечаток принятой части помнится — повтор той же части не применяется, ответ тот же.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from typing import Any, Final, NamedTuple

from awgbot.agent.channels.telegram.model import UiLoaded

from .db import Db
from .meta import REPORT
from .schema import KIND

log = logging.getLogger("awgbot.bot.store")

# отпечаток последней принятой части (sha256 содержимого, как у агента — им тот же файл узнаётся при повторе)
PRINT: Final = "part"
MARK: Final = f"{REPORT}:"              # отметки окон итогов по чатам: `report:<чат>`


class _Table(NamedTuple):
    select: str                         # строки части в порядке базы: история и окна держат порядок по rowid
    insert: str
    clear: str
    types: tuple[type, ...]


TABLES: Final[dict[str, _Table]] = {
    "ui_nav": _Table("SELECT chat_id, message_id FROM ui_nav ORDER BY rowid",
                     "INSERT INTO ui_nav (chat_id, message_id) VALUES (?, ?)", "DELETE FROM ui_nav", (int, int)),
    "ui_nav_history": _Table("SELECT chat_id, message_id FROM ui_nav_history ORDER BY rowid",
                             "INSERT INTO ui_nav_history (chat_id, message_id) VALUES (?, ?)",
                             "DELETE FROM ui_nav_history", (int, int)),
    "ui_content": _Table("SELECT chat_id, message_id FROM ui_content ORDER BY rowid",
                         "INSERT INTO ui_content (chat_id, message_id) VALUES (?, ?)", "DELETE FROM ui_content",
                         (int, int)),
    "ui_live": _Table("SELECT key, chat, message, at FROM ui_live ORDER BY rowid",
                      "INSERT INTO ui_live (key, chat, message, at) VALUES (?, ?, ?, ?)", "DELETE FROM ui_live",
                      (str, int, int, str)),
    "ui_report": _Table("SELECT chat, message, at FROM ui_report ORDER BY rowid",
                        "INSERT INTO ui_report (chat, message, at) VALUES (?, ?, ?)", "DELETE FROM ui_report",
                        (int, int, str)),
}


class _Part(NamedTuple):
    bot: int | None
    rows: dict[str, list[tuple[Any, ...]]]
    marks: list[tuple[str, str]]


def export(db: Db, bot: int | None) -> bytes:
    """Часть интерфейса — JSON; `bot` — номер своего бота (`None` — бот себя ещё не назвал: такая часть нигде не
    ляжет)."""
    with db.read() as cur:
        tables = {name: [list(r) for r in cur.execute(t.select)] for name, t in TABLES.items()}
        marks = {str(k): str(v) for k, v in cur.execute(
            "SELECT key, value FROM ui_meta WHERE substr(key, 1, ?) = ? ORDER BY key", (len(MARK), MARK))}
    doc = {"kind": KIND, "bot": bot, "tables": tables, "marks": marks}
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _fits(value: object, want: type) -> bool:
    return _int(value) if want is int else isinstance(value, want)


def _mark(key: object, value: object) -> bool:
    if not (isinstance(key, str) and isinstance(value, str) and key.startswith(MARK)):
        return False
    chat = key[len(MARK):]
    return chat.lstrip("-").isdigit()


def _parse(data: bytes) -> _Part | None:
    """Разобрать часть; не тот вид или не разобрать — None. Таблица, которой в части нет, — пустая; таблица, которой
    нет в перечне, — не наша забота (вид тот же: новая таблица вида не меняет)."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("kind") != KIND:
        return None
    bot, tables, marks = doc.get("bot"), doc.get("tables", {}), doc.get("marks", {})
    if not (bot is None or _int(bot)) or not isinstance(tables, dict) or not isinstance(marks, dict):
        return None
    rows: dict[str, list[tuple[Any, ...]]] = {}
    for name, table in TABLES.items():
        got = tables.get(name, [])
        if not isinstance(got, list):
            return None
        for row in got:
            if not isinstance(row, list) or len(row) != len(table.types) or \
                    not all(_fits(v, t) for v, t in zip(row, table.types)):
                return None
        rows[name] = [tuple(r) for r in got]
    if not all(_mark(k, v) for k, v in marks.items()):
        return None
    return _Part(bot, rows, [(str(k), str(v)) for k, v in marks.items()])


def load(db: Db, data: bytes, bot: int | None) -> UiLoaded:
    """Принять часть. Не тот вид или не разобрать — `why=format`, база не тронута. Часть чужого бота (или бот —
    свой или её — себя не назвал) — ничего не ложится, `why` пусто: принимать нечего, но и формат верен. Своя —
    замена названного одной транзакцией; та же часть второй раз не применяется."""
    part = _parse(data)
    if part is None:
        return UiLoaded(why="format")
    if bot is None or part.bot != bot:
        log.warning("часть интерфейса из копии — от другого бота: не принята")
        return UiLoaded(why="")
    seal = hashlib.sha256(data).hexdigest()
    try:
        with db.tx() as cur:
            row = cur.execute("SELECT value FROM ui_meta WHERE key = ?", (PRINT,)).fetchone()
            if row is not None and str(row[0]) == seal:
                return UiLoaded(why="")
            for name, table in TABLES.items():
                cur.execute(table.clear)
                cur.executemany(table.insert, part.rows[name])
            cur.execute("DELETE FROM ui_meta WHERE substr(key, 1, ?) = ?", (len(MARK), MARK))
            cur.executemany("INSERT INTO ui_meta (key, value) VALUES (?, ?)", part.marks)
            cur.execute("INSERT INTO ui_meta (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (PRINT, seal))
    except sqlite3.IntegrityError:                     # два меню одного чата, повтор строки: часть не нашего вида
        return UiLoaded(why="format")
    return UiLoaded(why="")


__all__ = ["MARK", "PRINT", "TABLES", "export", "load"]
