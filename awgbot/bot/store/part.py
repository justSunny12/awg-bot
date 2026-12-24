"""Часть интерфейса в резервной копии (файл копии `state/ui.json`): снимок следов интерфейса из `ui.db` и их приём.

Формат — вид базы (`schema.KIND`): следы интерфейса одного формата и в базе, и в копии. Состав — перечень
разрешённого (`TABLES`), а не «всё, кроме»: новая таблица базы в часть сама не попадает, пока её не назовут здесь.
Едут: номер своего бота; живое меню, история меню и служебные сообщения чатов — то, что копия и прежде переносила
на другой хост. Не едут: записи живых сообщений и окна итогов обновления с отметками момента чатов (ход набора,
итоги и подключение шлюза остаются за текущим хостом — агент держит их ход текущим так же), обещание перезапуска
(его исполняет процесс, который его дал), журнал отправленного (строки очереди того агента, а не этого), ожидания
ответа действия (только в памяти), пояс и отпечаток показа (их узнают заново), снимки списков и записи сообщений
(следы интерфейса, а не данные). Приём не трогает того, что не едет.

Принимается только часть своего бота: номера сообщений чужого бота в том же чате совпадают со своими, и `/start`
удалил бы свои сообщения по чужим номерам. Номер своего бота — из токена, без сети: недоступный Telegram не делает
свою часть чужой. Своя часть заменяет названное одной транзакцией (как копия заменяла таблицу интерфейса);
отпечаток принятой части помнится — повтор той же части не применяется, ответ тот же.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from typing import Any, Final, NamedTuple, TypeGuard

from awgbot.agent.channels.telegram.model import UiLoaded

from .db import Db
from .schema import KIND

log = logging.getLogger("awgbot.bot.store")

# отпечаток последней принятой части (sha256 содержимого, как у агента — им тот же файл узнаётся при повторе)
PRINT: Final = "part"
# целые части ложатся в INTEGER sqlite: шире 64 бит sqlite не примет — такая часть не нашего вида, а не сбой базы
INT_MIN: Final = -(1 << 63)
INT_MAX: Final = (1 << 63) - 1


class _Table(NamedTuple):
    select: str                         # строки части в порядке базы: история держит порядок по rowid
    insert: str
    clear: str
    types: tuple[type, ...]


TABLES: Final[dict[str, _Table]] = {
    "ui_nav": _Table("SELECT chat_id, message_id FROM ui_nav ORDER BY rowid",
                     "INSERT INTO ui_nav (chat_id, message_id) VALUES (?, ?)", "DELETE FROM ui_nav", (int, int)),
    "ui_nav_history": _Table("SELECT chat_id, message_id FROM ui_nav_history ORDER BY rowid",
                             "INSERT INTO ui_nav_history (chat_id, message_id) VALUES (?, ?)",
                             "DELETE FROM ui_nav_history", (int, int)),
    "ui_content": _Table("SELECT chat_id, message_id, issued FROM ui_content ORDER BY rowid",
                         "INSERT INTO ui_content (chat_id, message_id, issued) VALUES (?, ?, ?)",
                         "DELETE FROM ui_content", (int, int, int)),
}


class _Part(NamedTuple):
    bot: int
    rows: dict[str, list[tuple[Any, ...]]]


def export(db: Db, bot: int) -> bytes:
    """Часть интерфейса — JSON; `bot` — номер своего бота."""
    with db.read() as cur:
        tables = {name: [list(r) for r in cur.execute(t.select)] for name, t in TABLES.items()}
    doc = {"kind": KIND, "bot": bot, "tables": tables}
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and INT_MIN <= value <= INT_MAX


def _fits(value: object, want: type) -> bool:
    return _int(value) if want is int else isinstance(value, want)


def _parse(data: bytes) -> _Part | None:
    """Разобрать часть; не тот вид или не разобрать — None. Таблица, которой в части нет, — пустая; таблица, которой
    нет в перечне, — не наша забота (вид тот же: новая таблица вида не меняет). Глубина вложенности сверх стека
    разбора — тоже не наш вид."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("kind") != KIND:
        return None
    bot, tables = doc.get("bot"), doc.get("tables", {})
    if not _int(bot) or not isinstance(tables, dict):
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
    return _Part(bot, rows)


def load(db: Db, data: bytes, bot: int) -> UiLoaded:
    """Принять часть; `bot` — номер своего бота. Не тот вид или не разобрать — `why=format`, база не тронута. Часть
    чужого бота — ничего не ложится, `why` пусто: принимать нечего, но и формат верен. Своя — замена названного
    одной транзакцией; та же часть второй раз не применяется. Отказ базы, кроме нарушения её правил, — исключение
    вызывающему: часть не принята и не отвергнута."""
    part = _parse(data)
    if part is None:
        return UiLoaded(why="format")
    if part.bot != bot:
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
            cur.execute("INSERT INTO ui_meta (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (PRINT, seal))
    except sqlite3.IntegrityError:                     # два меню одного чата, повтор строки: часть не нашего вида
        return UiLoaded(why="format")
    return UiLoaded(why="")


__all__ = ["INT_MAX", "INT_MIN", "PRINT", "TABLES", "export", "load"]
