"""rebuild.py — часть шага 1: таблицы без снятых столбцов и в порядке свежей схемы.

SQLite не умеет убрать столбец с ограничением и не умеет переставить столбцы:
таблица собирается заново — новая по описанию свежей схемы, строки переносятся
по именам столбцов, прежняя удаляется, новая встаёт на её имя. Именно в таком
порядке: переименование прежней таблицы переписало бы ссылки детей на её новое
имя. Внешние ключи на время шага выключены (`Step.fk_off`) — иначе удаление
прежней таблицы-родителя унесло бы строки детей каскадом; целость ключей шаг
сверяет перед коммитом.

Перестраивается таблица, у которой шаг снимает или добавляет столбцы, и любая,
где столбцы стоят не в порядке свежей схемы (базы, прошедшие через прежние
досоздания столбцов): после шага у всех установок один порядок.

Правила переноса:
- столбец есть в обеих — переносится по имени;
- столбец только в новой — выражением из `COMPUTED`, а если его там нет —
  значением по умолчанию;
- столбец только в прежней — должен быть назван в `DROPPED`: неизвестный
  столбец живой базы молча не теряется, шаг останавливается с его именем;
- счётчик номеров таблицы (`sqlite_sequence`) сохраняется: номер удалённой
  строки не выдаётся заново — на него ссылаются истории.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Final, Mapping

from ...migrate import Counts, Ctx, Tally
from .identity import Moved

MOVED: Final = "перенесено"
_NEW: Final = "__new_"
# оператор может начинаться строками комментария: само слово CREATE — с начала своей строки
_CREATE: Final = re.compile(r"^[ \t]*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)", re.I | re.M)
_INDEX: Final = re.compile(r"^[ \t]*CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?[A-Za-z_][A-Za-z0-9_]*\s+ON\s+"
                           r"([A-Za-z_][A-Za-z0-9_]*)", re.I | re.M)

# столбцы прежней схемы, которых в новой нет: куда делись их данные — в `identity`
DROPPED: Final[Mapping[str, frozenset[str]]] = {
    "clients": frozenset({"tg_id", "tg_name", "tg_name_at", "tg_username", "invite_code"}),
    "reserve_peer": frozenset({"peer_admin_id"}),
    "clients_histories": frozenset({"tg_id"}),
    "device_friend_histories": frozenset({"friend_tg_id", "friend_code"}),
}
# столбцы новой схемы, которых в прежней нет: выражение над строкой прежней таблицы `o`
COMPUTED: Final[Mapping[str, Mapping[str, str]]] = {
    "clients": {"participant_id": "(SELECT i.participant_id FROM identities i WHERE i.provider = 'telegram' "
                                  "AND i.subject = CAST(o.tg_id AS TEXT))"},
    "clients_histories": {"who": "CASE WHEN o.tg_id IS NULL THEN NULL ELSE 'telegram:' || o.tg_id END"},
    "device_friend_histories": {"who": "CASE WHEN o.friend_tg_id IS NULL THEN NULL "
                                       "ELSE 'telegram:' || o.friend_tg_id END"},
}
# таблицы прежней схемы, которых в новой нет: ожидающие коды уже перенесены хэшами
GONE: Final = ("device_friend",)


def _columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [str(r[1]) for r in con.execute(f"PRAGMA table_info({table})")]


def _tables(con: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _count(con: sqlite3.Connection, table: str) -> int:
    return int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _sequence(con: sqlite3.Connection, table: str) -> int | None:
    if "sqlite_sequence" not in _tables(con):
        return None
    row = con.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
    return None if row is None else int(row[0])


def _one(con: sqlite3.Connection, table: str, create: str, indexes: list[str]) -> Tally | None:
    """Перестроить одну таблицу; `None` — она уже по описанию свежей схемы."""
    new = _NEW + table
    con.execute(f"DROP TABLE IF EXISTS {new}")
    found = _CREATE.search(create)
    if found is None:
        raise RuntimeError(f"описание таблицы {table} не разобрано")
    con.execute(create[:found.start(1)] + new + create[found.end(1):])
    old_cols, new_cols = _columns(con, table), _columns(con, new)
    if old_cols == new_cols and table not in DROPPED and table not in COMPUTED:
        con.execute(f"DROP TABLE {new}")
        return None
    unknown = sorted(set(old_cols) - set(new_cols) - DROPPED.get(table, frozenset()))
    if unknown:
        raise RuntimeError(f"в таблице {table} живой базы есть столбцы, которых схема не знает: "
                           + ", ".join(unknown))
    computed = COMPUTED.get(table, {})
    targets, sources = [], []
    for col in new_cols:
        if col in old_cols:
            targets.append(col)
            sources.append(f"o.{col}")
        elif col in computed:
            targets.append(col)
            sources.append(computed[col])
    before = _count(con, table)
    seq = _sequence(con, table)
    con.execute(f"INSERT INTO {new} ({', '.join(targets)}) SELECT {', '.join(sources)} FROM {table} o")
    con.execute(f"DROP TABLE {table}")
    con.execute(f"ALTER TABLE {new} RENAME TO {table}")
    if seq is not None:
        if con.execute("SELECT 1 FROM sqlite_sequence WHERE name = ?", (table,)).fetchone() is None:
            con.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq))
        else:
            con.execute("UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (seq, table))
    for statement in indexes:
        con.execute(statement)
    return Tally(before=before, accounted={MOVED: _count(con, table)})


def run(con: sqlite3.Connection, ctx: Ctx, moved: Moved) -> Counts:
    """Перестроить всё, что разошлось со свежей схемой (`ctx.schema` — её операторы)."""
    creates: dict[str, str] = {}
    indexes: dict[str, list[str]] = {}
    for statement in ctx.schema:
        found = _CREATE.search(statement)
        if found is not None:
            creates[found.group(1)] = statement
            continue
        found = _INDEX.search(statement)
        if found is not None:
            indexes.setdefault(found.group(1), []).append(statement)
    if not creates:
        raise RuntimeError("шагу не передано описание свежей схемы")
    live = _tables(con)
    out: dict[str, Tally] = {}
    rebuilt: list[str] = []
    for table in sorted(creates):
        if table not in live:
            continue                                    # появится вместе со свежей схемой сразу после шага
        tally = _one(con, table, creates[table], indexes.get(table, []))
        if tally is not None:
            out[f"перестройка {table}"] = tally
            rebuilt.append(table)
    for table in GONE:
        if table in live:
            con.execute(f"DROP TABLE {table}")
    ctx.log.info("схема: шаг %d — перестроено таблиц %d: %s", ctx.number, len(rebuilt), ", ".join(rebuilt) or "ни одной")
    return out
