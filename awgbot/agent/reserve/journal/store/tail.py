"""tail.py — хвост старой эпохи в базе (`jrn_tail`): отложенный до точки расхождения (`hold`), откаченный к отправке
(`wait`) и хвост из открытия по журналу (`open`); шаг готовности хвоста с границей `cut`; отложенные закрытые ключи.

Хвост из открытия лежит под своим состоянием и под своими ключами строк: номер записи плюс `OPEN_KEY`. Ключ строки
таблицы — номер, а уступка эпохи кладёт свои события в ту же таблицу по их номерам, и номера новой эпохи совпадают с
номерами записей хвоста из открытия: под общими ключами уступка заменила бы их. Читатели видят номер записи как есть.

Шаг готовности (`finalize`) — единственное место, где хвост делится. Точка расхождения известна: события хвоста по
неё у держателя есть — прочь из хвоста (в базе остаются); остальные откатываются в базе по прежним значениям (под
отметкой применения: база — снова на точке расхождения, события держателя лягут без столкновений) и делятся по
моменту события: раньше границы `cut` (или границы нет) — к отправке; не раньше либо не сравнить — прочь целиком,
держателю не едет. Делится событие таблиц классов «решение», «маска», «секрет», «история» и ключей-решений
состояния; операции над счётчиками и данные хоста границей не делятся. Сбросы и сложения счётчиков не откатываются
(они не решения о строках), данные хоста — тоже: держатель их не вернёт.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Final, Sequence

from awgbot.agent.kernel import state as kstate
from awgbot.agent.reserve.journal.store import moments
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store._rows import (DEVICE, DEVICE_PUB, Ev, ForeignKeyBroken, ForeignKeys, Rows,
                                                      Schema, ev_of, state_add, state_change, state_delete,
                                                      state_has)
from awgbot.agent.reserve.journal.store.classes import DECISION, HISTORY, MASK, SECRET, qname
from awgbot.agent.reserve.journal.store.model import COUNTER_OPS, Epoch, JrnEvent, Num, TailCut, TailState
from awgbot.agent.reserve.journal.store.own import event_of
from awgbot.agent.reserve.journal.store.schema import META, TAIL
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.reserve.journal")

# ключ строки хвоста из открытия — номер записи плюс это число (шапка)
OPEN_KEY: Final = 1 << 48
# отложенные закрытые ключи устройств хвоста: открытый ключ → закрытый
KEYS: Final = "rsv_tail_keys"

_ROW: Final = f"CASE WHEN state = 'open' THEN i - {OPEN_KEY} ELSE i END"
_DIVIDED: Final = frozenset({DECISION, MASK, SECRET, HISTORY})
_SP: Final = "jrn_undo"


class TailPart:
    def __init__(self, ctx: Ctx, rows: Rows) -> None:
        self._ctx: Final = ctx
        self._rows: Final = rows
        divided: set[str] = set()
        for rec in ctx.registry.of_kind("db"):
            jrn = rec.data.get("jrn")
            kinds = set(jrn.values()) if isinstance(jrn, dict) else {jrn}
            if kinds & _DIVIDED:
                divided.add(rec.name)
        self._divided: Final = frozenset(divided)

    # ── чтение ───────────────────────────────────────────────────────────────
    def held(self) -> bool:
        return self._ctx.kernel.conn().execute(f"SELECT 1 FROM {TAIL} WHERE state = 'hold' LIMIT 1").fetchone() \
            is not None

    def rows(self, states: tuple[TailState, ...] = ("wait",)) -> tuple[JrnEvent, ...]:
        marks = ", ".join("?" for _ in states)
        got = self._ctx.kernel.conn().execute(f"SELECT {_ROW} AS n, e, t, op, k, c, o, at FROM {TAIL} "
                                              f"WHERE state IN ({marks}) ORDER BY state, n", tuple(states)).fetchall()
        return tuple(sorted((event_of(tuple(r)) for r in got), key=lambda ev: ev.i))

    # ── снятие ───────────────────────────────────────────────────────────────
    def drop(self, cur: sqlite3.Cursor | None, state: TailState, numbers: Sequence[Num] | None = None) -> Num:
        if cur is not None:
            return self._drop_in(cur, state, numbers)
        with self._ctx.tx() as own:
            n = self._drop_in(own, state, numbers)
            self._ctx.counters_only()
        return n

    @staticmethod
    def _drop_in(cur: sqlite3.Cursor, state: TailState, numbers: Sequence[Num] | None) -> Num:
        if numbers is None:
            return int(cur.execute(f"DELETE FROM {TAIL} WHERE state = ?", (state,)).rowcount)
        return sum(int(cur.execute(f"DELETE FROM {TAIL} WHERE state = ? AND {_ROW} = ?", (state, int(i))).rowcount)
                   for i in numbers)

    # ── шаг готовности ───────────────────────────────────────────────────────
    def finalize(self, cur: sqlite3.Cursor, *, fork: Num, cut: Moment | None, e: Epoch) -> TailCut:
        fork = int(fork)
        known = int(cur.execute(f"DELETE FROM {TAIL} WHERE state = 'hold' AND i <= ?", (fork,)).rowcount)
        evs = self._held_events(cur)
        sent = [ev for ev in evs if self._goes(ev, cut)]
        dropped = [ev for ev in evs if not self._goes(ev, cut)]
        if evs:
            self._stash(cur, sent)
            self._roll_back(cur, evs)
            cur.executemany(f"UPDATE {TAIL} SET state = 'wait' WHERE state = 'hold' AND i = ?",
                            [(ev.i,) for ev in sent])
            cur.execute(f"DELETE FROM {TAIL} WHERE state = 'hold'")
        cur.execute(f"UPDATE {META} SET applied = ? WHERE id = 1 AND applied < ?", (fork, fork))
        if cut is not None:
            got = cur.execute(f"SELECT dropped_e, dropped_n FROM {META} WHERE id = 1").fetchone()
            was_e, was_n = (int(got[0]), int(got[1])) if got is not None else (0, 0)
            if dropped or was_e != int(e):
                # отброшенное под эпохой гостя копится: шаг той же эпохи без хвоста счёт не обнуляет
                n = len(dropped) + (was_n if was_e == int(e) else 0)
                cur.execute(f"UPDATE {META} SET dropped_e = ?, dropped_n = ? WHERE id = 1", (int(e), n))
        if evs:
            log.warning("журнал: хвост старой эпохи после %s — откачено %d, к отправке %d, отброшено границей %d",
                        fork, len(evs), len(sent), len(dropped))
        return TailCut(known=known, sent=len(sent), dropped=len(dropped))

    def finalize_held(self, cur: sqlite3.Cursor, point: Num) -> Num:
        """Отложенный хвост — по точку, без границы (возврат права записи гостю той же транзакцией)."""
        got = self.finalize(cur, fork=point, cut=None, e=0)
        return got.sent

    def _held_events(self, cur: sqlite3.Cursor) -> list[Ev]:
        out: list[Ev] = []
        for r in cur.execute(f"SELECT i, e, t, op, k, c, o, at FROM {TAIL} WHERE state = 'hold' ORDER BY i").fetchall():
            je = event_of(tuple(r))
            try:
                out.append(ev_of(je))
            except ValueError:
                log.warning("журнал: событие хвоста %s (%s %s) не разобрано — уходит без отката", je.i, je.op, je.t)
                out.append(Ev(i=je.i, e=je.e, t=je.t, op=je.op, k={}, c=None, o=None, at=je.at, src=je))
        return out

    def _goes(self, ev: Ev, cut: Moment | None) -> bool:
        """К отправке: границы нет, событие границей не делится или его момент строго раньше границы."""
        if cut is None or ev.op in COUNTER_OPS:
            return True
        if ev.t != kstate.WIRE and ev.t not in self._divided:
            return True
        return moments.after(str(cut), ev.at) is True

    # ── откат по прежним значениям ───────────────────────────────────────────
    def _roll_back(self, cur: sqlite3.Cursor, evs: list[Ev]) -> None:
        cur.execute(f"UPDATE {META} SET applying = 1 WHERE id = 1")
        try:
            fk = ForeignKeys(cur)
            schema = Schema(cur)
            for ev in sorted(evs, key=lambda x: x.i, reverse=True):
                why = self._undo(cur, ev, schema, fk)
                if why:
                    log.warning("журнал: событие хвоста %s (%s %s) не откатилось: %s", ev.i, ev.op, ev.t, why)
        finally:
            cur.execute(f"UPDATE {META} SET applying = 0 WHERE id = 1")

    def _undo(self, cur: sqlite3.Cursor, ev: Ev, schema: Schema, fk: ForeignKeys) -> str:
        if ev.op in COUNTER_OPS or not self._rows.classes.tail(ev.t):
            return ""
        table = self._rows.table_of(ev)
        if not table:
            return ""
        cols, _pk = schema.of(table)
        if not cols:
            return ""
        cur.execute(f"SAVEPOINT {_SP}")
        try:
            if ev.t == kstate.WIRE:
                self._undo_state(cur, ev, table)
            else:
                self._undo_row(cur, ev, set(cols))
            if fk.broken(table):
                raise ForeignKeyBroken("ссылка на строку, которой нет")
        except sqlite3.Error as e:
            cur.execute(f"ROLLBACK TO {_SP}")
            cur.execute(f"RELEASE {_SP}")
            return str(e)[:160]
        cur.execute(f"RELEASE {_SP}")
        return ""

    def _undo_row(self, cur: sqlite3.Cursor, ev: Ev, have: set[str]) -> None:
        rows = self._rows
        table = qname(ev.t)
        k = {c: v for c, v in ev.k.items() if c in have}
        where, args = rows.where(k, ev.t)
        if ev.op == "U" and where:
            back = {c: v for c, v in (ev.o or {}).items() if c in have and c not in k and (ev.c or {}).get(c) != v}
            if back:
                sets = ", ".join(f"{qname(c)} = ?" for c in back)
                cur.execute(f"UPDATE main.{table} SET {sets}{where}", list(back.values()) + args)
        elif ev.op == "I" and where:
            cur.execute(f"DELETE FROM main.{table}{where}", args)
        elif ev.op == "D":
            vals = {**{c: v for c, v in (ev.o or {}).items() if c in have}, **k}
            rows.make_room(cur, ev.t, k)
            if vals and not (where and cur.execute(f"SELECT 1 FROM main.{table}{where}", args).fetchone()):
                names = ", ".join(qname(c) for c in vals)
                cur.execute(f"INSERT INTO main.{table} ({names}) VALUES ({', '.join('?' for _ in vals)})",
                            list(vals.values()))

    @staticmethod
    def _undo_state(cur: sqlite3.Cursor, ev: Ev, table: str) -> None:
        key = ev.k.get("key")
        if not isinstance(key, str):
            return
        if ev.op == "U":
            back = (ev.o or {}).get("value")
            if "value" in (ev.o or {}) and (ev.c or {}).get("value") != back:
                state_change(cur, table, key, back)
        elif ev.op == "I":
            state_delete(cur, table, key)
        elif ev.op == "D" and not state_has(cur, table, key):
            state_add(cur, table, key, (ev.o or {}).get("value"))

    # ── отложенные закрытые ключи ────────────────────────────────────────────
    @staticmethod
    def _keys(con: sqlite3.Cursor | sqlite3.Connection) -> dict[str, str]:
        raw = kstate.get(con, KEYS)
        try:
            got = json.loads(raw) if raw else {}
        except ValueError:
            got = {}
        return {str(a): str(b) for a, b in got.items()} if isinstance(got, dict) else {}

    def _secret_col(self) -> str | None:
        sec = self._rows.secrets(DEVICE)
        return sec[0] if sec else None

    def _stash(self, cur: sqlite3.Cursor, evs: list[Ev]) -> None:
        """Закрытые ключи устройств, которые откат удалит (вставки хвоста): держатель вернёт устройство без ключа (его
        у гостевого экземпляра нет) — ключ ждёт тут, пока устройство не вернётся событием держателя."""
        col, idc = self._secret_col(), self._rows.id_col(DEVICE)
        if col is None or not idc:
            return
        keys: dict[str, str] = {}
        for ev in evs:
            if ev.t == DEVICE and ev.op == "I" and ev.k.get(idc) is not None:
                got = cur.execute(f"SELECT {qname(DEVICE_PUB)}, {qname(col)} FROM main.{qname(DEVICE)} "
                                  f"WHERE {qname(idc)} = ?", (ev.k[idc],)).fetchone()
                if got is not None and got[0] and got[1]:
                    keys[str(got[0])] = str(got[1])
        if keys:
            kstate.put(cur, KEYS, json.dumps({**self._keys(cur), **keys}))

    def keys_restore(self) -> Num:
        keys = self._keys(self._ctx.kernel.conn())
        col = self._secret_col()
        if not keys or col is None:
            return 0
        n = 0
        with self._ctx.kernel.tx(immediate=True) as cur:
            cur.execute(f"UPDATE {META} SET applying = 1 WHERE id = 1")
            try:
                for pub, priv in list(keys.items()):
                    got = cur.execute(f"UPDATE main.{qname(DEVICE)} SET {qname(col)} = ? WHERE {qname(DEVICE_PUB)} = ? "
                                      f"AND ({qname(col)} IS NULL OR {qname(col)} = '')", (priv, pub))
                    if got.rowcount:
                        n += 1
                        keys.pop(pub)
            finally:
                cur.execute(f"UPDATE {META} SET applying = 0 WHERE id = 1")
            kstate.put(cur, KEYS, json.dumps(keys) if keys else "")
            self._ctx.counters_only()
        return n


__all__ = ["KEYS", "OPEN_KEY", "TailPart"]
