"""
supersede.py — часть пакета rsvjrn (см. __init__): спорное своего хвоста гостя
при возврате ему права записи — разрешить сразу, без разбора человеком.

Перебазирование (rebase) оставляет спорную колонку за держателем. Здесь держатель
— сам гость, а «чужое» значение — решение основы из её событий, которые гость
применил после точки расхождения. Правило — позднее решение главнее: момент
правки хвоста (`at` события хвоста) против момента последнего события основы
по той же строке и колонке (`jrn_events` после точки, не новой эпохи):

| что позже | итог |
|---|---|
| правка хвоста | значение хвоста поверх (маска — биты хвоста), захватом — событием новой эпохи |
| решение основы или моменты равны | правка хвоста заменена, в новую эпоху не идёт |
| событий основы по колонке нет (база разошлась не её решением) | правка хвоста |

Удаление хвоста строки, которую основа меняла, — так же: позже хвост — строка
прочь. Строки, которой уже нет, занятого уникального значения и того, что от
не вставшего зависит, правка хвоста не перекрывает — заменена. Ссылки на номера
(перенос id внутри хвоста) здесь не пересчитываются: правка ссылки и правка
строки, заведённой самим хвостом, — тоже заменена (иначе легла бы на чужую строку).

Только для возврата права записи гостю (agent/reserve/journal/guestj): общий
перенос хвоста у основы и в переездах оставляет спорное держателю, как прежде.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from awgbot.agent.kernel import state as _state
from awgbot.util.dbnames import refs_from

from . import qname as _q
from .apply import Event
from .apply import _table as _tb
from .classes import MASK_COLUMNS, SECRET_COLUMNS
from .rebase import Report, _where


def _moment(at: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(at))
    except ValueError:
        return None


def _later(a: str, b: str) -> bool:
    """Момент a позже b (с поясом — по времени; не разобрать — строкой)."""
    ma, mb = _moment(a), _moment(b)
    if ma is not None and mb is not None and (ma.tzinfo is None) == (mb.tzinfo is None):
        return ma > mb
    return str(a) > str(b)


def _holder_at(conn: Any, ev: Event, cols: tuple[str, ...], fork: int, epoch: int) -> str:
    """Момент последнего события основы после точки по строке ev (меняло одну из cols; пусто —
    любое); нет — пусто."""
    rows = conn.execute("SELECT k, c, at FROM main.jrn_events WHERE t = ? AND i > ? AND e != ? ORDER BY i DESC",
                        (ev.t, int(fork), int(epoch))).fetchall()
    for k, c, at in rows:
        if json.loads(k or "{}") != ev.k:
            continue
        changed = json.loads(c) if c else {}
        if not cols or any(col in changed for col in cols):
            return str(at or "")
    return ""


def _tail_born(tail: list[Event], ev: Event) -> bool:
    return any(x.t == ev.t and x.op == "I" and x.k == ev.k and x.i < ev.i for x in tail)


def resolve(conn: Any, rpt: Report, tail: list[Event], fork: int) -> list[dict]:
    """В транзакции перебазирования (before_commit) — спорное по правилу «позднее главнее».
    `fork` — точка расхождения хвоста. Возвращает заменённые правки: таблица, ключ (как в
    отчёте — без значений секретов), колонка, моменты хвоста и основы; значения полей — нет."""
    by_i = {ev.i: ev for ev in tail}
    epoch = int(conn.execute("SELECT epoch FROM main.jrn_meta WHERE id = 1").fetchone()[0])
    gone: list[dict] = []
    for d in rpt.disputed:
        ev = by_i.get(int(d.get("i") or 0))
        col = str(d.get("col") or "")
        kind = str(d.get("kind") or "")
        holder_at = ""
        won = False
        if ev is not None and not d.get("orphan") and not _tail_born(tail, ev):
            if kind == "column" and col and not any(col == c for _p, c, _cond in refs_from(ev.t)):
                holder_at = _holder_at(conn, ev, (col,), fork, epoch)
                won = (not holder_at or _later(ev.at, holder_at)) and _put(conn, ev, col)
            elif kind == "delete":
                holder_at = _holder_at(conn, ev, (), fork, epoch)
                won = (not holder_at or _later(ev.at, holder_at)) and _drop(conn, ev)
        if not won:
            gone.append({"table": str(d.get("table") or ""), "key": dict(d.get("key") or {}), "col": col,
                         "kind": kind, "tail_at": ev.at if ev is not None else "", "holder_at": holder_at})
    return gone


def _put(conn: Any, ev: Event, col: str) -> bool:
    """Значение хвоста поверх (маска — биты, которые хвост менял); не встало — False."""
    mine = (ev.c or {}).get(col)
    if mine is None and col in SECRET_COLUMNS.get(ev.t, ()):
        return False                                      # пустой секрет — «не трогать», а не значение
    where, args = _where(ev.k)
    row = conn.execute(f"SELECT {_q(col)} FROM main.{_q(_tb(ev))} WHERE {where}", args).fetchone()
    if row is None:
        return False
    if col in MASK_COLUMNS.get(ev.t, ()) and ev.o and col in ev.o:
        base, cur = int(ev.o[col] or 0), int(row[0] or 0)
        bits = base ^ int(mine or 0)
        mine = (cur & ~bits) | (int(mine or 0) & bits)
    conn.execute("SAVEPOINT jrn_sup")
    try:
        if ev.t == _state.WIRE:
            done = _state.change(conn, str(ev.k["key"]), mine, schema="main")
        else:
            done = conn.execute(f"UPDATE main.{_q(_tb(ev))} SET {_q(col)} = ? WHERE {where}", [mine] + args).rowcount > 0
        conn.execute("RELEASE jrn_sup")
        return bool(done)
    except conn.IntegrityError:                           # соединение несёт классы ошибок DB-API
        conn.execute("ROLLBACK TO jrn_sup")
        conn.execute("RELEASE jrn_sup")
        return False


def _drop(conn: Any, ev: Event) -> bool:
    where, args = _where(ev.k)
    conn.execute("SAVEPOINT jrn_sup")
    try:
        n = conn.execute(f"DELETE FROM main.{_q(_tb(ev))} WHERE {where}", args).rowcount
        conn.execute("RELEASE jrn_sup")
        return n > 0
    except conn.IntegrityError:                           # соединение несёт классы ошибок DB-API
        conn.execute("ROLLBACK TO jrn_sup")
        conn.execute("RELEASE jrn_sup")
        return False
