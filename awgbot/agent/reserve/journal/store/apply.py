"""
apply.py — часть пакета rsvjrn (см. __init__): применение событий держателя к
базе следующего (основа в отъезде, процесс открытия у резерва).

Одна транзакция на пачку: `applying = 1` в начале и `0` в конце той же
транзакции — триггеры запрета и захвата молчат только для применителя
(другие соединения отметки не видят). Событие записывается в `jrn_events`
самим применителем, с номером и эпохой держателя; `applied` — последний
применённый номер. Номер не больше `applied` — повтор, пропуск (идемпотентно).

Событие — физический образ строки: колонки, которой у применителя нет,
отбрасываются; таблица, которой нет, — в отчёт «не встало». Операции над
счётчиками (`month`, `period`, `tmerge`) повторяются той же SQL, что у
держателя (infra/db/traffic).

Таблица, где общие для пары не все строки (dbnames.ROWS), несёт рядом свои
строки применителя — привязку `cli:root`, ключи API, код администратора. Событие
до них не дотягивается: условие общей строки стоит в каждом `WHERE`. Номер,
который событие несёт своей строке, такая местная строка могла занять (следующий
пишет их сам, из той же последовательности) — тогда она уступает номер: на номера
привязок никто не ссылается, а строка держателя обязана лечь под своим, иначе её
следующие правки и удаление не найдут её.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from awgbot.agent.kernel import state as _state

from . import admit as _admit, qname as _q
from .classes import NOT_TAIL, SECRET_COLUMNS

# Соседи прежнего слоя: имена ставит сборка прежнего пути (awgbot/util/rsvjrn) при импорте —
# модуль их не импортирует.
OWN_ID: Any = None                                  # awgbot.util.dbnames.OWN_ID
rows_sql: Any = None                                # awgbot.util.dbnames.rows_sql


@dataclass
class Event:
    i: int
    e: int
    t: str
    op: str
    k: dict
    c: dict | None = None
    o: dict | None = None
    at: str = ""

    @classmethod
    def from_row(cls, row) -> "Event":
        i, e, t, op, k, c, o, at = row
        return cls(int(i), int(e), str(t), str(op), json.loads(k or "{}"),
                   json.loads(c) if c else None, json.loads(o) if o else None, str(at or ""))

    def row(self) -> tuple:
        return (self.i, self.e, self.t, self.op, json.dumps(self.k, ensure_ascii=False, sort_keys=True),
                json.dumps(self.c, ensure_ascii=False) if self.c is not None else None,
                json.dumps(self.o, ensure_ascii=False) if self.o is not None else None, self.at)


@dataclass
class Applied:
    """Итог пачки: последний номер, применённые (повторы с номером не больше `applied`
    пропущены), не вставшие (таблица или ключ)."""
    last: int = 0
    done: list[Event] = field(default_factory=list)
    lost: list[tuple[Event, str]] = field(default_factory=list)


def _columns(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA main.table_info({_q(table)})")]


def _where(k: dict, table: str = "") -> tuple[str, list]:
    """Условие по ключу строки; у таблицы с местными строками — ещё и «строка общая»:
    событие не правит и не удаляет строку этого хоста, даже назвав её ключ."""
    if not k:
        return "", []
    shared = rows_sql(table)
    return (" WHERE " + " AND ".join(f"{_q(c)} IS ?" for c in k) + (f" AND {shared}" if shared else ""),
            list(k.values()))


def _make_room(conn, table: str, k: dict) -> None:
    """Номер строки события занят местной строкой применителя — она уходит на свободный
    номер. Только у таблиц со своим номером и условием общих строк; занято общей строкой —
    не трогать (вставка поверх неё — её значения)."""
    shared = rows_sql(table)
    if not shared or table not in OWN_ID or k.get("id") is None:
        return
    t = _q(table)
    if conn.execute(f"SELECT 1 FROM main.{t} WHERE id = ? AND NOT ({shared})", (k["id"],)).fetchone():
        conn.execute(f"UPDATE main.{t} SET id = (SELECT MAX(id) + 1 FROM main.{t}) WHERE id = ?", (k["id"],))


def _drop_null_secrets(table: str, vals: dict) -> dict:
    """Пустой секрет в событии — «не трогать»: у бота на резерве закрытых ключей основы нет."""
    sec = SECRET_COLUMNS.get(table, ())
    return {c: v for c, v in vals.items() if not (c in sec and v is None)}


def _table(ev: Event) -> str:
    """Таблица базы события: у события состояния имя на проводе — не имя таблицы (шов)."""
    return _state.event_table(ev.t, ev.k)


def _state_row(conn, ev: Event) -> None:
    """Событие состояния — операциями шва: таблицу ключа и время записи знает он.
    Исходы те же, что у общего пути: вставка поверх существующей строки — её
    значение, событие без значения существующую строку не трогает."""
    key = ev.k.get("key")
    if not isinstance(key, str):
        if ev.op == "I":
            raise sqlite3.IntegrityError("событие состояния без ключа")
        return
    has_value = "value" in (ev.c or {})
    value = (ev.c or {}).get("value")
    if ev.op == "I":
        if not has_value and _state.has(conn, key, schema="main"):
            return
        _state.put(conn, key, value, schema="main")          # значения нет — отказ NOT NULL, как у общего пути
    elif ev.op == "U" and has_value:
        _state.change(conn, key, value, schema="main")
    elif ev.op == "D":
        _state.delete(conn, key, schema="main")


def _row(conn, ev: Event, cols: list[str]) -> None:
    if ev.t == _state.WIRE:
        return _state_row(conn, ev)
    have = set(cols)
    table = _q(_table(ev))
    k = {c: v for c, v in ev.k.items() if c in have}
    if ev.op == "I":
        vals = {**{c: v for c, v in (ev.c or {}).items() if c in have}, **k}
        _make_room(conn, ev.t, k)
        where, args = _where(k, ev.t)
        if k and conn.execute(f"SELECT 1 FROM main.{table}{where}", args).fetchone():
            vals = _drop_null_secrets(ev.t, vals)
            if vals:                                       # строка уже есть (снимок её нёс) — значения события
                sets = ", ".join(f"{_q(c)} = ?" for c in vals)
                conn.execute(f"UPDATE main.{table} SET {sets}{where}", list(vals.values()) + args)
            return
        names = ", ".join(_q(c) for c in vals)
        marks = ", ".join("?" for _ in vals)
        conn.execute(f"INSERT INTO main.{table} ({names}) VALUES ({marks})", list(vals.values()))
    elif ev.op == "U":
        vals = _drop_null_secrets(ev.t, {c: v for c, v in (ev.c or {}).items() if c in have})
        if not vals:
            return
        where, args = _where(k, ev.t)
        sets = ", ".join(f"{_q(c)} = ?" for c in vals)
        conn.execute(f"UPDATE main.{table} SET {sets}{where}", list(vals.values()) + args)
    elif ev.op == "D":
        where, args = _where(k, ev.t)
        if where:
            conn.execute(f"DELETE FROM main.{table}{where}", args)


def _counter_op(conn, ev: Event) -> None:
    """Операции держателя над счётчиками — той же SQL, что у infra/db/traffic."""
    if ev.op == "month":
        conn.execute("UPDATE device_traffic SET traffic_rx_month = 0, traffic_tx_month = 0, "
                     "rf_rx_month = 0, rf_tx_month = 0")
        if ev.k.get("month"):                              # метка дельт счётчиков — по сбросу держателя
            _state.put(conn, "last_monthly_reset", str(ev.k["month"]))
    elif ev.op == "period":
        conn.execute("UPDATE device_traffic SET traffic_rx_period = 0, traffic_tx_period = 0 "
                     "WHERE device_id IN (SELECT id FROM devices WHERE client_id = ?)", (int(ev.k["client_id"]),))
    elif ev.op == "tmerge":
        src, dst = int(ev.k["src"]), int(ev.k["dst"])
        cols = ("traffic_rx_month", "traffic_tx_month", "traffic_rx_period", "traffic_tx_period",
                "rf_rx_month", "rf_tx_month")
        sets = ", ".join(f"{c} = {c} + COALESCE((SELECT {c} FROM device_traffic WHERE device_id = ?), 0)" for c in cols)
        conn.execute(f"UPDATE device_traffic SET {sets} WHERE device_id = ?", [src] * len(cols) + [dst])


def _state_undo(conn, ev: Event) -> str:
    """Откат своего события состояния по прежнему значению — операциями шва;
    возвращает причину, если не откатилось."""
    key = ev.k.get("key")
    if not isinstance(key, str):
        return ""
    try:
        conn.execute("SAVEPOINT jrn_undo")
        if ev.op == "U":
            back = (ev.o or {}).get("value")
            if "value" in (ev.o or {}) and (ev.c or {}).get("value") != back:
                _state.change(conn, key, back, schema="main")
        elif ev.op == "I":
            _state.delete(conn, key, schema="main")
        elif ev.op == "D" and not _state.has(conn, key, schema="main"):
            _state.add(conn, key, (ev.o or {}).get("value"), schema="main")
        conn.execute("RELEASE jrn_undo")
    except sqlite3.Error as e:
        conn.execute("ROLLBACK TO jrn_undo")
        conn.execute("RELEASE jrn_undo")
        return str(e)
    return ""


COUNTER_OPS = _admit.COUNTER_OPS


def apply(conn: sqlite3.Connection, events: list[Event], *, sender: "_admit.Sender | None" = None) -> Applied:
    """Применить события по номеру одной транзакцией (commit/rollback — здесь же).
    Соединение — с триггерами (DatabaseCore) или сырое: отметка applying глушит их.
    `sender` — чьи это события (отправитель — гость: да/нет или по событию): события
    второй стороны проходят приём (`admit`) — чужие таблицы и колонки в базу не идут,
    отвергнутое записывается без образа и попадает в отчёт «не встало». Без `sender`
    приёма нет: так применяются только свои события."""
    out = Applied()
    schema = _admit.Schema(conn)
    cols_cache: dict[str, list[str]] = {}
    conn.execute("BEGIN IMMEDIATE")                      # номер и схема — внутри: два применителя не применят одно дважды
    try:
        meta = conn.execute("SELECT applied FROM main.jrn_meta WHERE id = 1").fetchone()
        last = int(meta[0]) if meta else 0
        out.last = last
        tables = {r[0] for r in conn.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")}
        conn.execute("UPDATE main.jrn_meta SET applying = 1 WHERE id = 1")
        for ev in sorted(events, key=lambda x: x.i):
            if ev.i <= last:
                continue                                     # повтор — идемпотентно
            if sender is not None:
                got, why = _admit.admit(ev, _admit.of_sender(sender, ev), schema)
                if got is None:
                    # номер занят и пройден, образа нет: в базу и в журнал событий чужое не ложится
                    out.lost.append((ev, why))
                    conn.execute("INSERT OR REPLACE INTO main.jrn_events (i, e, t, op, k, c, o, at) "
                                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (ev.i, ev.e, "", "X", "{}", None, None, ev.at))
                    last = ev.i
                    continue
                ev = got
            if ev.op in COUNTER_OPS:
                _counter_op(conn, ev)
            elif _table(ev) not in tables:
                out.lost.append((ev, "таблицы нет"))
            else:
                if _table(ev) not in cols_cache:
                    cols_cache[_table(ev)] = _columns(conn, _table(ev))
                try:
                    conn.execute("SAVEPOINT jrn_ev")
                    _row(conn, ev, cols_cache[_table(ev)])
                    conn.execute("RELEASE jrn_ev")
                except sqlite3.IntegrityError as e:          # уникальность или связь — не встало, остальное идёт
                    conn.execute("ROLLBACK TO jrn_ev")
                    conn.execute("RELEASE jrn_ev")
                    out.lost.append((ev, str(e)))
            conn.execute("INSERT OR REPLACE INTO main.jrn_events (i, e, t, op, k, c, o, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         ev.row())
            last = ev.i
            out.done.append(ev)
        conn.execute("UPDATE main.jrn_meta SET applying = 0, applied = ? WHERE id = 1", (last,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out.last = last
    return out


def undo(conn: sqlite3.Connection, events: list[Event]) -> list[tuple[Event, str]]:
    """Откатить свои события (хвост старой эпохи) в базе по прежним значениям — в уже
    открытой транзакции с applying = 1 (зовущий ставит и снимает): база — снова на
    точке расхождения, события держателя лягут без столкновений, а хвост вернётся
    после перебазирования его событиями. Сбросы и сложения счётчиков не откатываются
    (они не решения о строках). Не откатившееся — в ответ (строкой журнала)."""
    lost: list[tuple[Event, str]] = []
    cols_cache: dict[str, list[str]] = {}
    for ev in sorted(events, key=lambda x: x.i, reverse=True):
        if ev.op in COUNTER_OPS or ev.t in NOT_TAIL:
            continue                                     # данные хоста держатель не вернёт — не откатывать
        if ev.t == _state.WIRE:
            bad = _state_undo(conn, ev)
            if bad:
                lost.append((ev, bad))
            continue
        table = _q(_table(ev))
        if _table(ev) not in cols_cache:
            cols_cache[_table(ev)] = _columns(conn, _table(ev))
        have = set(cols_cache[_table(ev)])
        if not have:
            continue
        k = {c: v for c, v in ev.k.items() if c in have}
        where, args = _where(k, ev.t)
        try:
            conn.execute("SAVEPOINT jrn_undo")
            if ev.op == "U" and where:
                back = {c: v for c, v in (ev.o or {}).items() if c in have and c not in k
                        and (ev.c or {}).get(c) != v}
                if back:
                    sets = ", ".join(f"{_q(c)} = ?" for c in back)
                    conn.execute(f"UPDATE main.{table} SET {sets}{where}", list(back.values()) + args)
            elif ev.op == "I" and where:
                conn.execute(f"DELETE FROM main.{table}{where}", args)
            elif ev.op == "D":
                vals = {**{c: v for c, v in (ev.o or {}).items() if c in have}, **k}
                _make_room(conn, ev.t, k)
                if vals and not (where and conn.execute(f"SELECT 1 FROM main.{table}{where}", args).fetchone()):
                    names = ", ".join(_q(c) for c in vals)
                    conn.execute(f"INSERT INTO main.{table} ({names}) VALUES ({', '.join('?' for _ in vals)})",
                                 list(vals.values()))
            conn.execute("RELEASE jrn_undo")
        except sqlite3.Error as e:
            conn.execute("ROLLBACK TO jrn_undo")
            conn.execute("RELEASE jrn_undo")
            lost.append((ev, str(e)))
    return lost
