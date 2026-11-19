"""triggers.py — временные триггеры соединения: запрет записи решений у следующего и захват событий у держателя.

Ставятся на каждое соединение ядра обратным вызовом `Kernel.on_connect` (`CREATE TEMP TRIGGER … ON main.<таблица>`):
живут, пока живо соединение, в файле базы их нет. Запрет — когда роль строки эпохи не `holder` и это не транзакция
применения (`applying = 0`; применитель ставит 1 и снимает в той же транзакции — другие соединения отметки не
видят): `RAISE(ABORT, GUARD_TOKEN)`, ядро поднимает `WriteHeld`. Захват — когда `capture = 1` (пара с журналом) и
не применение: событие ложится в таблицу событий той же транзакцией, что и запись. `UPDATE OF <колонки решений>` не
срабатывает на запись счётчиков опросом, условие `IS NOT` — на запись того же значения. Сырые соединения (реплика,
снимок, слияние) триггеров не имеют.

Запрет и захват — разные триггеры: захват требует JSON-функций SQLite и не встаёт без них (или на сборке, которая
отвергнет его тело), а запрет от этого не должен пропасть никогда. Таблица, в которую пишет тело триггера, — без
имени схемы: SQLite не принимает `INSERT INTO main.…` внутри триггера; во временном триггере имя без схемы находит
таблицу main.

Что захватывать, решают классы реестра (`classes.py`): решения и маски — всегда, секреты и история — только у
гостя, хост основы — только у основы. У таблицы, где общие для пары не все строки (`rows` реестра), условие строки
стоит в `WHEN` и запрета, и захвата: строку этого хоста следующий пишет сам, и событием она не уходит. Правка
судится по обеим сторонам (`OLD` или `NEW`): строка, вошедшая в общие или вышедшая из них, — тоже решение. Ключи
состояния — решения (`jrn = "решение"`) сторожат свои тройки триггеров на таблице владельца, а событие несёт имя
состояния на проводе (`kernel.state.WIRE`) — оно от таблицы не зависит.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from typing import Final

from awgbot.agent.kernel import state as kstate
from awgbot.agent.kernel.db import GUARD_TOKEN
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store.classes import Classes, lit, qname
from awgbot.agent.reserve.journal.store.schema import EVENTS, META

log = logging.getLogger("awgbot.reserve.journal")

Schema = dict[str, list[tuple[str, int]]]                # таблица → [(колонка, позиция в ключе или 0)]

# те же условия — у событий, которые держатель пишет сам мимо триггеров (операции над счётчиками, дельты)
CAPTURE_FROM: Final = f"FROM main.{META} m WHERE m.id = 1 AND m.capture = 1 AND m.applying = 0"
AT_NOW: Final = "strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00'"   # с поясом: наивный момент читался бы чужим
GUARD: Final = (f"(SELECT role FROM main.{META} WHERE id = 1) <> 'holder' "
                f"AND (SELECT applying FROM main.{META} WHERE id = 1) = 0")
_RAISE: Final = f"SELECT RAISE(ABORT, {lit(GUARD_TOKEN)}) WHERE {GUARD};"


def _obj(cols: list[str], side: str) -> str:
    """json_object('a', NEW."a", …); пусто — '{}'."""
    if not cols:
        return "'{}'"
    return "json_object(" + ", ".join(f"{lit(c)}, {side}.{qname(c)}" for c in cols) + ")"


def _event(table: str, op: str, keys: list[str], side_k: str, c_cols: list[str], c_side: str | None,
           o_cols: list[str], o_side: str | None) -> str:
    c = _obj(c_cols, c_side) if c_side else "NULL"
    o = _obj(o_cols, o_side) if o_side else "NULL"
    return (f"INSERT INTO {EVENTS} (e, t, op, k, c, o, at) SELECT m.epoch, {lit(table)}, {lit(op)}, "
            f"{_obj(keys, side_k)}, {c}, {o}, {AT_NOW} {CAPTURE_FROM};")


def _trig(name: str, when: str, body: str) -> str:
    return f"CREATE TEMP TRIGGER IF NOT EXISTS {name} {when} BEGIN {body} END"


class Statements:
    """Тексты триггеров одного реестра и одного вида сборки."""

    def __init__(self, classes: Classes, guest: bool) -> None:
        self._cls: Final = classes
        self._guest: Final = guest

    def _shared(self, table: str, *sides: str) -> str:
        """Условие «строка общая для пары» для `WHEN`; пусто — общие все строки таблицы."""
        parts = [self._cls.rows_sql(table, side) for side in sides]
        if not parts[0]:
            return ""
        return parts[0] if len(parts) == 1 else "(" + " OR ".join(f"({p})" for p in parts) + ")"

    def _on(self, table: str, event: str, *sides: str, changed: str = "") -> str:
        """`AFTER <событие> ON main.<таблица> [WHEN …]`: условие правки и условие строки."""
        shared = self._shared(table, *sides)
        when = f"({changed}) AND {shared}" if changed and shared else changed or shared
        return f"AFTER {event} ON main.{qname(table)}" + (f" WHEN {when}" if when else "")

    def _tables(self, schema: Schema) -> list[tuple[str, list[tuple[str, int]]]]:
        """Таблицы базы с классом журнала в реестре; прочих журнал не знает."""
        known = set(self._cls.tables())
        return [(t, spec) for t, spec in schema.items() if t in known]

    def _state(self, schema: Schema) -> list[tuple[str, str]]:
        """Таблицы состояния базы с ключами-решениями: (таблица, ключи литералами SQL)."""
        return [(name, ", ".join(lit(k) for k in keys)) for name, keys in self._cls.state_decisions() if name in schema]

    def deny(self, schema: Schema) -> list[str]:
        out: list[str] = []
        if META not in schema:
            return out                                    # таблиц журнала нет — запрещать не по чему
        for table, spec in self._tables(schema):
            cols = [c for c, _pk in spec]
            denied = self._cls.denied_columns(table, cols)
            if not denied:
                continue
            if len(denied) == len(cols):                  # строка целиком — решение: и вставка, и удаление
                out.append(_trig(f"jrn_deny_{table}_i", self._on(table, "INSERT", "NEW"), _RAISE))
                out.append(_trig(f"jrn_deny_{table}_d", self._on(table, "DELETE", "OLD"), _RAISE))
            changed = " OR ".join(f"OLD.{qname(c)} IS NOT NEW.{qname(c)}" for c in denied)
            of = ", ".join(qname(c) for c in denied)
            out.append(_trig(f"jrn_deny_{table}_u", self._on(table, f"UPDATE OF {of}", "OLD", "NEW", changed=changed),
                             _RAISE))
        for st, keys in self._state(schema):
            on = f"ON main.{st}"
            out.append(_trig(f"jrn_deny_{st}_i", f"AFTER INSERT {on} WHEN NEW.key IN ({keys})", _RAISE))
            out.append(_trig(f"jrn_deny_{st}_u", f"AFTER UPDATE {on} WHEN (NEW.key IN ({keys}) OR OLD.key IN ({keys})) "
                                                 "AND (OLD.value IS NOT NEW.value OR OLD.key IS NOT NEW.key)", _RAISE))
            out.append(_trig(f"jrn_deny_{st}_d", f"AFTER DELETE {on} WHEN OLD.key IN ({keys})", _RAISE))
        return out

    def capture(self, schema: Schema) -> list[str]:
        out: list[str] = []
        if META not in schema or EVENTS not in schema:
            return out
        for table, spec in self._tables(schema):
            cols = [c for c, _pk in spec]
            keys = [c for c, pk in sorted(spec, key=lambda x: x[1]) if pk]
            if self._cls.history_captured(table, self._guest):
                # история: дописка вместе с решением на резерве — основе (чистка по сроку — своя у каждой)
                body = _event(table, "I", [], "NEW", [c for c in cols if c not in keys], "NEW", [], None)
                out.append(_trig(f"jrn_cap_{table}_i", self._on(table, "INSERT", "NEW"), body))
                continue
            cap = self._cls.captured_columns(table, cols, self._guest)
            if not cap:
                continue
            out.append(_trig(f"jrn_cap_{table}_i", self._on(table, "INSERT", "NEW"),
                             _event(table, "I", keys, "NEW", cap, "NEW", [], None)))
            out.append(_trig(f"jrn_cap_{table}_d", self._on(table, "DELETE", "OLD"),
                             _event(table, "D", keys, "OLD", [], None, cap, "OLD")))
            changed = " OR ".join(f"OLD.{qname(c)} IS NOT NEW.{qname(c)}" for c in cap)
            of = ", ".join(qname(c) for c in cap)
            out.append(_trig(f"jrn_cap_{table}_u", self._on(table, f"UPDATE OF {of}", "OLD", "NEW", changed=changed),
                             _event(table, "U", keys, "OLD", cap, "NEW", cap, "OLD")))
        wire = kstate.WIRE
        for st, names in self._state(schema):
            on = f"ON main.{st}"
            out.append(_trig(f"jrn_cap_{st}_i", f"AFTER INSERT {on} WHEN NEW.key IN ({names})",
                             _event(wire, "I", ["key"], "NEW", ["value"], "NEW", [], None)))
            out.append(_trig(f"jrn_cap_{st}_u", f"AFTER UPDATE {on} WHEN (NEW.key IN ({names}) "
                                                f"OR OLD.key IN ({names})) AND (OLD.value IS NOT NEW.value OR OLD.key IS NOT NEW.key)",
                             _event(wire, "U", ["key"], "NEW", ["value"], "NEW", ["value"], "OLD")))
            out.append(_trig(f"jrn_cap_{st}_d", f"AFTER DELETE {on} WHEN OLD.key IN ({names})",
                             _event(wire, "D", ["key"], "OLD", [], None, ["value"], "OLD")))
        return out


def schema_of(conn: sqlite3.Connection) -> Schema:
    """Таблица → [(колонка, позиция в первичном ключе или 0)] по порядку схемы."""
    names = [str(r[0]) for r in conn.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'").fetchall()]
    return {t: [(str(r[1]), int(r[5])) for r in conn.execute(f"PRAGMA main.table_info({qname(t)})").fetchall()]
            for t in names}


def json_ok(conn: sqlite3.Connection) -> bool:
    """Есть ли у SQLite JSON-функции: без них события не пишутся."""
    try:
        got = conn.execute("SELECT json_object('a', 1)").fetchone()
    except sqlite3.OperationalError:                      # no such function
        return False
    return got is not None and got[0] == '{"a":1}'


class TriggerPart:
    """Обратный вызов `Kernel.on_connect`: `hook(conn)`. `capture_failed` — код, почему захват не встал (`json` — нет
    JSON-функций, `sql` — база отвергла тело); пусто — встал."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self.statements: Final = Statements(ctx.classes, ctx.guest)
        self.capture_failed = ""
        self._lock: Final = threading.Lock()
        self._swept = False

    def hook(self, conn: sqlite3.Connection) -> bool:
        """Поставить триггеры на соединение; `False` — таблиц журнала ещё нет (рано: ядро позовёт снова после
        `rehook`). Запрет ставится всегда, его ошибка — наружу; захват — только при JSON-функциях, его отказ —
        строкой журнала (один раз) и кодом `capture_failed`: частичный захват хуже никакого."""
        schema = schema_of(conn)
        deny = self.statements.deny(schema)
        if META not in schema:
            return False
        self._sweep(conn)
        for s in deny:
            conn.execute(s)
        if not json_ok(conn):
            with self._lock:
                if not self.capture_failed:
                    log.warning("журнал: в SQLite нет JSON-функций — события не пишутся")
                self.capture_failed = "json"
            return True
        try:
            for s in self.statements.capture(schema):
                conn.execute(s)
        except sqlite3.Error as e:
            names = conn.execute("SELECT name FROM sqlite_temp_master WHERE type = 'trigger' "
                                 "AND name LIKE 'jrn_cap_%'").fetchall()
            for (name,) in names:
                conn.execute(f"DROP TRIGGER IF EXISTS temp.{qname(str(name))}")
            with self._lock:
                if self.capture_failed != "sql":
                    log.error("журнал: захват событий не поставлен: %s", e)
                self.capture_failed = "sql"
        return True

    def _sweep(self, conn: sqlite3.Connection) -> None:
        """Отметка применения, по ошибке ушедшая в коммит, не должна заглушить запрет: на первом соединении процесса —
        снова 0 (только если стоит; соединение без транзакции, правка — своей фиксацией)."""
        with self._lock:
            if self._swept:
                return
            self._swept = True
        got = conn.execute(f"SELECT applying FROM main.{META} WHERE id = 1").fetchone()
        if got is not None and got[0] and not conn.in_transaction:
            conn.execute(f"UPDATE main.{META} SET applying = 0 WHERE id = 1 AND applying <> 0")
            conn.commit()


__all__ = ["AT_NOW", "CAPTURE_FROM", "GUARD", "Statements", "TriggerPart", "json_ok", "schema_of"]
