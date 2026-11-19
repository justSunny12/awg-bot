"""rebase.py — перенос хвоста старой эпохи второй стороны поверх базы держателя.

Хвост — события бывшего держателя после точки расхождения. Журнала новой эпохи для сравнения нет (подтверждённые
события удаляются), поэтому сравнение — по значениям: у события есть прежние значения колонок (`o`) — то, что было на
этом месте до правки хвоста. Для каждой изменённой колонки:

| в базе держателя сейчас | итог |
|---|---|
| прежнее значение хвоста | правка хвоста применяется |
| новое значение хвоста | уже так — ничего |
| другое | **спорное**: позднее решение главнее |

Спорное разрешается сразу, без разбора человеком: момент правки хвоста (`at` его события) против момента последнего
решения держателя по той же строке и колонке (`moments`: его живые события до начала переноса и моменты
подтверждённых решений). Позже — строго: моменты равны, момент держателя неизвестен или моменты не сравнить —
остаётся держатель.

- `column` — колонку меняли обе стороны: хвост позже — его значение поверх, иначе — значение держателя; у колонки
  класса «маска» биты без спора — побитно (бит, поставленный или снятый хвостом, ставится, если держатель этот бит
  не менял; менял так же — не спор), спорные биты — того, кто позже; вставка маски по существующему ключу — правка;
- `delete` — хвост удаляет строку, которую держатель менял: момент держателя — самый поздний по изменённым им
  колонкам; хвост позже — строка удаляется, иначе остаётся;
- `gone` — строки у держателя уже нет, либо событие зависит от не вставшей вставки: правка хвоста заменена;
- `unique`, `failed` — занятое уникальное значение (по коду SQLite), ссылка на строку, которой нет, отказ базы:
  правка хвоста заменена;
- служебные колонки (`quiet` реестра) — не спор: применяется, если держатель не трогал, иначе — его значение.

Цепочка правок хвоста по одной колонке идёт по порядку номеров: проигравшая первая не мешает выиграть следующей,
более поздней. Моменты держателя — только по событиям, которые были до начала переноса: правки, которые пишет сам
перенос, решениями держателя не считаются.

- вставка — как есть; номер строки занят (таблица со своим номером, `id` реестра) — новый номер и перенос ссылок
  (`refs` реестра) в следующих событиях хвоста: ключи, ссылки и прежние значения сравниваются и пишутся в номерах
  держателя; конфликт уникальности — заменена; не встала строка, ради которой хвост завёл её родителя
  (`sole_child`), — родитель снимается и считается не вставшим: профиль хвоста остаётся ждать, а не становится
  активным без аккаунта, и его приглашение (строка с условной ссылкой на профиль) не гасится;
- `month`, `period` — пропуск: сбросы по времени держатель делает сам;
- `tmerge` — обе строки счётчиков на месте — сложить портом счётчиков; иначе пропуск;
- данные хоста (`tail = false`) и таблицы, которой нет, — пропуск; приём по классам — как у применения, отвергнутое —
  пропуск.

Каждое событие — своей точкой сохранения: спорное и не вставшее не отменяют остального. Ссылки проверяются отложенно
(`PRAGMA defer_foreign_keys = ON`) и после каждого события — новое нарушение: событие не встало (`failed`).
Применённое пишется соединением держателя в транзакции вызывающего — захват превращает его в события моей эпохи, и
они идут второй стороне обычным порядком; момент у них — события хвоста, которое их породило, но не позже переноса
(`moments.stamp`). Сводка — полный список спорного, без обрезки: у каждой строки `won` — чьё значение осталось.
"""
from __future__ import annotations

import sqlite3
from typing import Final, Sequence

from awgbot.agent.kernel import state as kstate
from awgbot.agent.reserve.journal.store import moments
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store._rows import (DEVICE, PROFILE, Ev, ForeignKeyBroken, ForeignKeys, Rows,
                                                      Schema, Values, as_int, err_kind, ev_of, holds, state_add,
                                                      state_change)
from awgbot.agent.reserve.journal.store.admit import Admit
from awgbot.agent.reserve.journal.store.classes import MASK, qname
from awgbot.agent.reserve.journal.store.disputes import HOLDER, TAIL, Draft, Finder
from awgbot.agent.reserve.journal.store.model import JrnEvent, Report
from awgbot.proto.types import Moment

_SP: Final = "jrn_rb"


def _mask(base: object, mine: object, cur: object) -> tuple[int, bool]:
    """Побитно: биты, которые хвост менял (base → mine), — его, если держатель их не менял по-другому; (итог, был ли
    спор)."""
    b, m, c = as_int(base) or 0, as_int(mine) or 0, as_int(cur) or 0
    tail_bits, holder_bits = b ^ m, b ^ c
    clash = tail_bits & holder_bits & (m ^ c)
    result = (c & ~tail_bits) | (m & tail_bits)
    return (result & ~clash) | (c & clash), bool(clash)


class RebasePart:
    def __init__(self, ctx: Ctx, rows: Rows, admit: Admit) -> None:
        self._ctx: Final = ctx
        self._rows: Final = rows
        self._admit: Final = admit

    def rebase(self, cur: sqlite3.Cursor, tail: Sequence[JrnEvent], *, from_guest: bool, now: Moment) -> Report:
        schema = Schema(cur)
        kept: list[Ev] = []
        skipped = 0
        for je in tail:
            try:
                ev = self._admit.admit(ev_of(je), from_guest, schema)
            except ValueError:
                ev = None
            if ev is None:
                skipped += 1
            else:
                kept.append(ev)
        run = _Run(self._ctx, self._rows, cur, schema, str(now))
        run.skipped = skipped
        for ev in sorted(kept, key=lambda x: x.i):
            run.one(ev)
        return Report(moved=run.moved, skipped=run.skipped,
                      disputed=tuple(d.final(self._rows) for d in run.disputes))


class _Run:
    """Один перенос: номера держателя для строк хвоста, не вставшие вставки, заведённое хвостом, сводка."""

    def __init__(self, ctx: Ctx, rows: Rows, cur: sqlite3.Cursor, schema: Schema, now: str) -> None:
        self._ctx: Final = ctx
        self._rows: Final = rows
        self._cur: Final = cur
        self._schema: Final = schema
        self._now: Final = now
        self._find: Final = Finder(rows, cur)
        self._fk: Final = ForeignKeys(cur)
        self._mom: Final = moments.Holder.at_start(cur)  # решения держателя — до первой правки переноса
        self._masks: Final = rows.classes.of_class(MASK)
        self.id_map: dict[str, dict[int, int]] = {t: {} for t in rows.own_id}
        self.failed: dict[str, set[int]] = {t: set() for t in rows.own_id}     # вставки, не вставшие
        self.born: dict[str, dict[int, int]] = {t: {} for t in rows.own_id}    # заведённое хвостом: его номер → мой
        self.unbound: set[int] = set()                    # профили хвоста, чей участник не встал
        self.disputes: list[Draft] = []
        self.moved = 0
        self.skipped = 0

    # ── одно событие ─────────────────────────────────────────────────────────
    def one(self, ev: Ev) -> None:
        cur = self._cur
        if self._code_kept(ev):
            self.skipped += 1                             # следствие уже названного спора — не отдельная строка
            return
        if self._orphan(ev):
            idc = self._rows.id_col(PROFILE)
            if ev.t == PROFILE and ev.op == "U" and idc and as_int(ev.k.get(idc)) is not None:
                self.unbound.add(int(as_int(ev.k[idc]) or 0))
            # строка хвоста не встала — её дальнейшие правки не должны лечь на чужую строку держателя
            name = (ev.c or {}).get("name") or (ev.o or {}).get("name")
            self.disputes.append(Draft("gone", ev.t, dict(ev.k), HOLDER, name=str(name) if name else None))
            return
        n0, skipped0 = len(self.disputes), self.skipped
        top = moments.top(cur)
        cur.execute(f"SAVEPOINT {_SP}")
        try:
            done = self._event(ev)
            table = self._rows.table_of(ev) or ev.t
            if done and self._fk.broken(table):
                raise ForeignKeyBroken("ссылка на строку, которой нет")
            moments.stamp(cur, top, ev.at, self._now)    # момент решения — хвоста, но не позже переноса
        except sqlite3.IntegrityError as e:
            cur.execute(f"ROLLBACK TO {_SP}")
            cur.execute(f"RELEASE {_SP}")
            self.skipped = skipped0
            for d in self.disputes[n0:]:                  # правка события не встала — осталось значение держателя
                d.won = HOLDER
            self._refused(ev, e)
            return
        cur.execute(f"RELEASE {_SP}")
        if done:
            self.moved += 1

    def _refused(self, ev: Ev, e: sqlite3.IntegrityError) -> None:
        vals = self._remap(ev.t, dict(ev.c or {}))
        col, taken = self._find.taken(ev.t, vals) if ev.op in ("I", "U") else (None, (None, None))
        idc = self._rows.id_col(ev.t)
        if ev.op == "I" and ev.t in self.failed and idc and as_int(ev.k.get(idc)) is not None:
            self.failed[ev.t].add(int(as_int(ev.k[idc]) or 0))
            self._fail_parent(ev)
        name = vals.get("name")
        self.disputes.append(Draft("unique" if err_kind(e) == "unique" else "failed", ev.t, dict(ev.k), HOLDER,
                                   col=col, tail=vals.get(col) if col else None,
                                   profile=self._find.profile(ev.t, ev.k, vals),
                                   device=self._find.device(ev.t, ev.k, vals), name=str(name) if name else None,
                                   taken=taken))

    def _event(self, ev: Ev) -> bool:
        """Одно событие хвоста; `True` — что-то применено."""
        if not self._rows.classes.tail(ev.t) or ev.op in ("month", "period"):
            self.skipped += 1                             # данные хоста; сбросы по времени держатель делает сам
            return False
        if ev.op == "tmerge":
            return self._merge(ev)
        table = self._rows.table_of(ev)
        if not table or table not in self._schema.tables():
            self.skipped += 1
            return False
        k = self._remap(ev.t, dict(ev.k))
        if ev.op == "I":
            return self._insert(ev, table, k)
        if ev.op == "U":
            return self._update(ev, table, k)
        if ev.op == "D":
            return self._delete(ev, table, k)
        self.skipped += 1
        return False

    def _merge(self, ev: Ev) -> bool:
        devices = self.id_map.get(DEVICE, {})
        src, dst = (devices.get(int(as_int(ev.k.get(n)) or 0), int(as_int(ev.k.get(n)) or 0)) for n in ("src", "dst"))
        counted = self._rows.counted
        col = self._rows.ref_col(counted, DEVICE, {}) if counted else None
        if col is None:
            self.skipped += 1
            return False
        have = {as_int(r[0]) for r in self._cur.execute(
            f"SELECT {qname(col)} FROM main.{qname(counted)} WHERE {qname(col)} IN (?, ?)", (src, dst)).fetchall()}
        if have != {src, dst}:
            self.skipped += 1
            return False
        self._ctx.counters.merge(src, dst)
        return True

    # ── номера держателя ─────────────────────────────────────────────────────
    def _remap(self, table: str, values: Values) -> Values:
        """Значения строки хвоста в номерах держателя. Ссылка с условием судится по той же строке — образ события
        несёт её целиком."""
        out = dict(values)
        for parent, col, when in self._rows.refs_from(table):
            got = as_int(out.get(col))
            if parent in self.id_map and got is not None and holds(when, out):
                out[col] = self.id_map[parent].get(got, out[col])
        idc = self._rows.id_col(table)
        got = as_int(out.get(idc)) if idc else None
        if table in self.id_map and got is not None:
            out[idc] = self.id_map[table].get(got, out[idc])
        return out

    def _orphan(self, ev: Ev) -> bool:
        """Событие про строку (или её детей), чья вставка из хвоста не встала."""
        vals = {**(ev.o or {}), **(ev.c or {}), **ev.k}
        for parent, ids in self.failed.items():
            if not ids:
                continue
            idc = self._rows.id_col(parent)
            if ev.t == parent and as_int(vals.get(idc)) in ids:
                return True
            if any(as_int(vals.get(col)) in ids for t, col, when in self._rows.refs_to(parent)
                   if t == ev.t and holds(when, vals) and vals.get(col) is not None):
                return True
        return False

    def _code_kept(self, ev: Ev) -> bool:
        """Гашение приглашения профиля, чья привязка не встала: принять его человек не смог — приглашение остаётся,
        профиль ждёт. Приглашение — строка с условной ссылкой на профиль."""
        if ev.op != "D" or not self.unbound:
            return False
        o = ev.o or {}
        return any(parent == PROFILE and when is not None and holds(when, o) and as_int(o.get(col)) in self.unbound
                   for parent, col, when in self._rows.refs_from(ev.t))

    def _fail_parent(self, ev: Ev) -> None:
        """Не встала строка, ради которой хвост завёл её родителя: родитель снимается и считается не вставшим —
        правки хвоста, которые на него ссылаются, уйдут в спорное, а не лягут."""
        link = self._rows.sole(ev.t)
        if link is None:
            return
        parent, column = link
        old = as_int((ev.c or {}).get(column))
        born = self.born.get(parent, {})
        if old is None or old not in born:
            return
        idc = self._rows.id_col(parent)
        self._cur.execute(f"DELETE FROM main.{qname(parent)} WHERE {qname(idc)} = ?", (born.pop(old),))
        self.failed[parent].add(old)

    # ── вставка, правка, удаление ────────────────────────────────────────────
    def _ins(self, table: str, vals: Values) -> None:
        names = list(vals)
        self._cur.execute(f"INSERT INTO main.{qname(table)} ({', '.join(qname(c) for c in names)}) "
                          f"VALUES ({', '.join('?' for _ in names)})", [vals[c] for c in names])

    def _insert(self, ev: Ev, table: str, k: Values) -> bool:
        cols = set(self._schema.of(table)[0])
        vals = self._rows.drop_null_secrets(
            ev.t, {c: v for c, v in self._remap(ev.t, {**(ev.c or {}), **k}).items() if c in cols})
        idc = self._rows.id_col(ev.t)
        if ev.t in self.id_map and idc and vals.get(idc) is not None:
            old = int(as_int(ev.k.get(idc, vals[idc])) or 0)
            if self._cur.execute(f"SELECT 1 FROM main.{qname(table)} WHERE {qname(idc)} = ?",
                                 (vals[idc],)).fetchone():
                vals.pop(idc)                             # номер занят строкой держателя — новый
                self._ins(table, vals)
                self.id_map[ev.t][old] = int(self._cur.execute("SELECT last_insert_rowid()").fetchone()[0])
            else:
                self._ins(table, vals)
            self.born[ev.t][old] = self.id_map[ev.t].get(old, old)
            return True
        if ev.t not in self.id_map and k and self._find.row(table, k) is not None:
            # строка с этим ключом у держателя уже есть (профиль один, подписка одна) — как правка; у колонок маски
            # прежнее значение хвоста — ноль: все биты вставки поставил хвост, и они ложатся побитно поверх держателя
            masks = self._masks.get(ev.t, ())
            o: Values = {col: 0 for col in (ev.c or {}) if col in masks}
            return self._update(Ev(i=ev.i, e=ev.e, t=ev.t, op="U", k=ev.k, c=ev.c, o=o, at=ev.at, src=ev.src),
                                table, k)
        if ev.t == kstate.WIRE:
            key = vals.get("key")
            if not isinstance(key, str):
                raise sqlite3.IntegrityError("событие состояния без ключа")
            state_add(self._cur, table, key, vals.get("value"))
            return True
        self._ins(table, vals)
        return True

    def _update(self, ev: Ev, table: str, k: Values) -> bool:
        row = self._find.row(table, k)
        # секрет основы у гостевого экземпляра пустой: не сравнивать; пустое — «не трогать»
        c = self._rows.drop_null_secrets(ev.t, self._remap(ev.t, dict(ev.c or {})))
        o = self._rows.drop_null_secrets(ev.t, self._remap(ev.t, dict(ev.o or {})))
        if row is None:
            name = o.get("name") or c.get("name")
            self.disputes.append(Draft("gone", ev.t, dict(ev.k), HOLDER, profile=self._find.profile(ev.t, k, c),
                                       device=self._find.device(ev.t, k, c), name=str(name) if name else None))
            return False
        sets: Values = {}
        masks, quiet = self._masks.get(ev.t, ()), self._rows.quiet(ev.t)
        for col, mine in c.items():
            if col in k or col not in row:
                continue
            if o and col in o and o[col] == mine:
                continue                                  # хвост эту колонку не менял
            cur_v = row[col]
            if cur_v == mine:
                continue
            if col in quiet:
                if o and col in o and cur_v == o[col]:
                    sets[col] = mine                      # служебное — применить, если держатель не трогал
                continue
            base = o.get(col, cur_v) if o else None
            if col in masks and base is not None:
                res, clash = _mask(base, mine, cur_v)
                won = clash and self._mom.tail_later(ev.at, ev.t, k, (col,))
                if won:                                   # спорные биты — хвоста: все биты, которые он менял
                    tail_bits = (as_int(base) or 0) ^ (as_int(mine) or 0)
                    res = ((as_int(cur_v) or 0) & ~tail_bits) | ((as_int(mine) or 0) & tail_bits)
                if res != cur_v:
                    sets[col] = res
                if clash:
                    self.disputes.append(self._column(ev, table, k, c, col, res if won else mine, cur_v, won))
                continue
            if o and col in o and cur_v == base:
                sets[col] = mine
                continue
            won = self._mom.tail_later(ev.at, ev.t, k, (col,))
            if won:
                sets[col] = mine
            self.disputes.append(self._column(ev, table, k, c, col, mine, cur_v, won))
        if not sets:
            return False
        if ev.t == kstate.WIRE:
            if "value" in sets:
                state_change(self._cur, table, str(k["key"]), sets["value"])
            return True
        where, args = self._rows.where(k, table, shared=False)
        self._cur.execute(f"UPDATE main.{qname(table)} SET {', '.join(f'{qname(x)} = ?' for x in sets)}{where}",
                          list(sets.values()) + args)
        return True

    def _delete(self, ev: Ev, table: str, k: Values) -> bool:
        row = self._find.row(table, k)
        if row is None:
            return False
        secret, quiet = self._rows.secrets(ev.t), self._rows.quiet(ev.t)
        # прежние значения — в номерах держателя: ссылка на строку, которую этот же хвост завёл под новым номером,
        # иначе выглядела бы правкой держателя
        o = {x: v for x, v in self._remap(ev.t, dict(ev.o or {})).items() if x not in secret}
        # служебную колонку держатель мог обновить сам — не повод не удалять
        changed = [col for col, v in o.items() if col in row and row[col] != v and col not in k and col not in quiet]
        if changed:
            won = self._mom.tail_later(ev.at, ev.t, k, changed)    # момент держателя — самый поздний по колонкам
            name = row.get("name")
            self.disputes.append(Draft("delete", ev.t, dict(ev.k), TAIL if won else HOLDER, col=changed[0],
                                       kept=row[changed[0]], profile=self._find.profile(ev.t, k, row),
                                       device=self._find.device(ev.t, k, row), name=str(name) if name else None))
            if not won:
                return False
        where, args = self._rows.where(k, table, shared=False)
        self._cur.execute(f"DELETE FROM main.{qname(table)}{where}", args)
        return True

    def _column(self, ev: Ev, table: str, k: Values, vals: Values, col: str, tail: object, kept: object,
                won: bool) -> Draft:
        """Спорное по колонке: `kept` — значение держателя до переноса, `tail` — хвоста; имя строки — держателя до
        правки (спор по имени, выигранный хвостом, сменит его ниже)."""
        return Draft("column", ev.t, dict(ev.k), TAIL if won else HOLDER, col=col, tail=tail, kept=kept,
                     profile=self._find.profile(ev.t, k, vals), device=self._find.device(ev.t, k, vals),
                     name=self._find.name(table, k))


__all__ = ["RebasePart"]
