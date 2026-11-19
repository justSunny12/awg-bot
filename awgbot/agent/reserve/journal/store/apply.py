"""apply.py — применение событий держателя к базе следующего (основа в отъезде, процесс открытия у резерва).

Одна транзакция на пачку: `applying = 1` в начале и `0` в конце той же транзакции — триггеры запрета и захвата молчат
только для применителя (другие соединения отметки не видят). Событие записывается в таблицу событий самим
применителем, с номером и эпохой держателя; `applied` — последний применённый номер. Номер не больше `applied` —
повтор, пропуск: повтор той же пачки не применяет её второй раз. Номер и схема читаются под замком записи: два
применителя не применят одно дважды.

Событие — физический образ строки: колонки, которой у применителя нет, отбрасываются; таблица, которой нет, — в
отчёт «не встало» (`no_table`). Уникальность и ссылка на строку, которой нет, — событие не встало (точка сохранения
на событие: остальное идёт); любой другой отказ откатывает всю пачку — половины пачки не остаётся. Операции над
счётчиками (`month`, `period`, `tmerge`) — портом счётчиков (`traffic`) в той же транзакции.

Таблица, где общие для пары не все строки (`rows` реестра), несёт рядом свои строки применителя — привязку
`cli:root`, код администратора. Событие до них не дотягивается: условие общей строки стоит в каждом `WHERE`. Номер,
который событие несёт своей строке, такая местная строка могла занять — тогда она уступает номер.
"""
from __future__ import annotations

import sqlite3
from typing import Callable, Final, Sequence

from awgbot.agent.kernel import state as kstate
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store._rows import (Ev, Rows, Schema, as_int, err_kind, ev_of, state_change,
                                                      state_delete, state_has, state_put)
from awgbot.agent.reserve.journal.store.admit import Admit
from awgbot.agent.reserve.journal.store.classes import qname
from awgbot.agent.reserve.journal.store.model import COUNTER_OPS, Applied, JrnEvent, Lost, LostWhy
from awgbot.agent.reserve.journal.store.schema import EVENTS, META
from awgbot.agent.traffic.model import Ym

Sender = Callable[[JrnEvent], bool]                       # отправитель события — гость

_SP: Final = "jrn_ev"
# отвергнутое приёмом: номер занят и пройден, образа нет — ни в базу, ни в чужую таблицу событие не ложится
_REFUSED: Final = ("", "U", "{}")


def _lost_why(e: sqlite3.Error) -> LostWhy:
    kind = err_kind(e)
    return "unique" if kind == "unique" else "foreign_key" if kind == "foreign_key" else "other"


class ApplyPart:
    def __init__(self, ctx: Ctx, rows: Rows, admit: Admit) -> None:
        self._ctx: Final = ctx
        self._rows: Final = rows
        self._admit: Final = admit

    def apply(self, batch: Sequence[JrnEvent], *, from_guest: bool) -> Applied:
        got = self._ctx.kernel.conn().execute(f"SELECT applied FROM {META} WHERE id = 1").fetchone()
        applied = int(got[0]) if got is not None else 0
        if all(je.i <= applied for je in batch):
            return Applied(last=applied, done=0, lost=())    # сначала чтение: повтор целиком не открывает запись
        # оператор всей базы: запись чужих таблиц — без имени владельца, такты владельцев будит любой коммит
        with self._ctx.kernel.tx(immediate=True) as cur:
            return self.run(cur, batch, lambda _ev: from_guest)

    def run(self, cur: sqlite3.Cursor, batch: Sequence[JrnEvent], sender: Sender) -> Applied:
        """Пачка в транзакции вызывающего (процесс открытия — та же, что строка эпохи гостя)."""
        cur.execute(f"INSERT OR IGNORE INTO {META} (id) VALUES (1)")
        got = cur.execute(f"SELECT applied FROM {META} WHERE id = 1").fetchone()
        last = int(got[0]) if got is not None else 0
        schema = Schema(cur)
        lost: list[Lost] = []
        done = 0
        cur.execute(f"UPDATE {META} SET applying = 1 WHERE id = 1")
        for je in sorted(batch, key=lambda x: int(x.i)):
            if je.i <= last:
                continue                                  # повтор — безвреден
            try:
                ev: Ev | None = self._admit.admit(ev_of(je), sender(je), schema)
            except ValueError:
                ev = None                                 # образ не объект JSON — не по форме
            if ev is None:
                lost.append(Lost(i=je.i, t=je.t[:64], why="admit"))
                cur.execute(f"INSERT OR REPLACE INTO {EVENTS} (i, e, t, op, k, c, o, at) "
                            "VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)", (je.i, je.e, *_REFUSED, je.at))
                last = je.i
                continue
            why = self._one(cur, ev, schema)
            if why is not None:
                lost.append(Lost(i=ev.i, t=ev.t[:64], why=why))
            cur.execute(f"INSERT OR REPLACE INTO {EVENTS} (i, e, t, op, k, c, o, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        ev.row())
            last = ev.i
            done += 1
        cur.execute(f"UPDATE {META} SET applying = 0, applied = ? WHERE id = 1", (last,))
        return Applied(last=last, done=done, lost=tuple(lost))

    def _one(self, cur: sqlite3.Cursor, ev: Ev, schema: Schema) -> LostWhy | None:
        if ev.op in COUNTER_OPS:
            self.counter(ev)
            return None
        table = self._rows.table_of(ev)
        if not table or table not in schema.tables():
            return "no_table"
        cur.execute(f"SAVEPOINT {_SP}")
        try:
            self.row(cur, ev, schema.of(table)[0])
        except sqlite3.IntegrityError as e:               # уникальность или связь — не встало, остальное идёт
            cur.execute(f"ROLLBACK TO {_SP}")
            cur.execute(f"RELEASE {_SP}")
            return _lost_why(e)
        cur.execute(f"RELEASE {_SP}")
        return None

    def counter(self, ev: Ev) -> None:
        """Операция держателя над счётчиками — портом владельца счётчиков (смысл колонок — у него)."""
        port = self._ctx.counters
        if ev.op == "month":
            port.month_replay(Ym(str(ev.k["month"])))
        elif ev.op == "period":
            port.period_replay(int(as_int(ev.k["client_id"]) or 0))
        elif ev.op == "tmerge":
            port.merge(int(as_int(ev.k["src"]) or 0), int(as_int(ev.k["dst"]) or 0))

    def row(self, cur: sqlite3.Cursor, ev: Ev, cols: list[str]) -> None:
        """Образ строки — в базу: вставка поверх существующей строки (её нёс снимок) — значения события; удаление
        строки, которой уже нет (её снял каскад той же пачки), — не спор: `DELETE` по ключу ничего не находит."""
        if ev.t == kstate.WIRE:
            self._state_row(cur, ev)
            return
        rows = self._rows
        have = set(cols)
        table = qname(ev.t)
        k = {c: v for c, v in ev.k.items() if c in have}
        if ev.op == "I":
            vals = {**{c: v for c, v in (ev.c or {}).items() if c in have}, **k}
            rows.make_room(cur, ev.t, k)
            where, args = rows.where(k, ev.t)
            if k and cur.execute(f"SELECT 1 FROM main.{table}{where}", args).fetchone():
                vals = rows.drop_null_secrets(ev.t, vals)
                if vals:
                    sets = ", ".join(f"{qname(c)} = ?" for c in vals)
                    cur.execute(f"UPDATE main.{table} SET {sets}{where}", list(vals.values()) + args)
                return
            names = ", ".join(qname(c) for c in vals)
            marks = ", ".join("?" for _ in vals)
            cur.execute(f"INSERT INTO main.{table} ({names}) VALUES ({marks})", list(vals.values()))
        elif ev.op == "U":
            vals = rows.drop_null_secrets(ev.t, {c: v for c, v in (ev.c or {}).items() if c in have})
            if not vals:
                return
            where, args = rows.where(k, ev.t)
            sets = ", ".join(f"{qname(c)} = ?" for c in vals)
            cur.execute(f"UPDATE main.{table} SET {sets}{where}", list(vals.values()) + args)
        elif ev.op == "D":
            where, args = rows.where(k, ev.t)
            if where:
                cur.execute(f"DELETE FROM main.{table}{where}", args)

    def _state_row(self, cur: sqlite3.Cursor, ev: Ev) -> None:
        """Ключ-решение состояния — в таблицу владельца по реестру. Исходы те же, что у строки: вставка поверх
        существующего ключа — значение события, событие без значения существующий ключ не трогает."""
        key = ev.k.get("key")
        table = self._rows.state_table(key)
        if table is None or not isinstance(key, str):
            if ev.op == "I":
                raise sqlite3.IntegrityError("событие состояния без ключа")
            return
        has_value = "value" in (ev.c or {})
        value = (ev.c or {}).get("value")
        if ev.op == "I":
            if not has_value and state_has(cur, table, key):
                return
            state_put(cur, table, key, value)
        elif ev.op == "U" and has_value:
            state_change(cur, table, key, value)
        elif ev.op == "D":
            state_delete(cur, table, key)


__all__ = ["ApplyPart", "Sender"]
