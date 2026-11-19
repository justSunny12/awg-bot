"""_rows.py — общие правила строк для применения, отката и переноса хвоста: событие разобранным, ссылки, номера и
уникальность по реестру, условие общих строк, запись ключей состояния, коды отказов базы.

Всё о чужих таблицах — из реестра, переданного сборке (поля `id`, `refs`, `unique`, `quiet`, `hidden`, `sole_child`,
`counter`, `rows`; ключи-решения состояния). Своих перечней таблиц нет, кроме двух опор, которых реестр не называет:
таблица профилей и таблица устройств (`PROFILE`, `DEVICE`) — к ним сводка спорного привязывает строку, а отложенные
закрытые ключи — устройство (по открытому ключу `DEVICE_PUB`: номер устройства у держателя может быть другим).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Final, Mapping

from awgbot.agent.kernel import state as kstate
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.journal.store.classes import SECRET, Classes, qname
from awgbot.agent.reserve.journal.store.image import cols_image, key_image
from awgbot.agent.reserve.journal.store.model import COUNTER_OPS, JrnEvent
from awgbot.proto.owners import Registry

PROFILE: Final = "clients"
DEVICE: Final = "devices"
DEVICE_PUB: Final = "public_key"

ROW_OPS: Final = ("I", "U", "D")

_CLOCK: Final = Clock()                                   # момент записи ключа состояния — как у шва

Values = dict[str, object]
When = tuple[str, str] | None
Con = sqlite3.Cursor | sqlite3.Connection


@dataclass(frozen=True)
class Ev:
    """Событие с разобранными образами; `src` — событие, как пришло (по нему отправитель различает стороны)."""
    i: int
    e: int
    t: str
    op: str
    k: Values
    c: Values | None
    o: Values | None
    at: str
    src: JrnEvent

    def row(self) -> tuple[object, ...]:
        """Строка таблицы событий (или хвоста) — образы канонически."""
        return (self.i, self.e, self.t, self.op, key_image(self.k), cols_image(self.c), cols_image(self.o), self.at)


def _obj(img: str | None, *, key: bool = False) -> Values | None:
    if img is None or img == "":
        return {} if key else None
    got = json.loads(img)
    if not isinstance(got, dict):
        raise ValueError("образ строки — не объект JSON")
    return {str(n): v for n, v in got.items()}


def ev_of(je: JrnEvent) -> Ev:
    """Событие → разобранное; образ не объект JSON — `ValueError`."""
    return Ev(i=int(je.i), e=int(je.e), t=str(je.t), op=str(je.op), k=_obj(je.k, key=True) or {}, c=_obj(je.c),
              o=_obj(je.o), at=str(je.at or ""), src=je)


def as_int(v: object) -> int | None:
    """Номер из значения образа (число или строка цифр); иначе `None`."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, (str, float)):
        try:
            return int(v)
        except ValueError:
            return None
    return None


def holds(when: When, values: Mapping[str, object]) -> bool:
    """Ссылка с условием действует в этой строке."""
    return when is None or values.get(when[0]) == when[1]


def err_kind(e: sqlite3.Error) -> str:
    """Отказ базы кодом SQLite (не текстом): `unique` (уникальность и первичный ключ), `foreign_key`, `other`."""
    name = getattr(e, "sqlite_errorname", "")
    if name in ("SQLITE_CONSTRAINT_UNIQUE", "SQLITE_CONSTRAINT_PRIMARYKEY"):
        return "unique"
    if name == "SQLITE_CONSTRAINT_FOREIGNKEY":
        return "foreign_key"
    return "other"


class Rows:
    """Что о строках таблиц говорит реестр — для применения, отката и переноса хвоста."""

    def __init__(self, registry: Registry, classes: Classes) -> None:
        self.classes: Final = classes
        db = registry.of_kind("db")
        self._id: Final = {r.name: r.facts.id_column for r in db if r.facts.id_column}
        self.own_id: Final = tuple(r.name for r in sorted((r for r in db if r.facts.id_column),
                                                          key=lambda r: r.facts.id_order))
        self._from: Final = {r.name: tuple((f.table, f.column, f.when) for f in r.facts.refs) for r in db}
        to: dict[str, list[tuple[str, str, When]]] = {}
        for r in db:
            for f in r.facts.refs:
                to.setdefault(f.table, []).append((r.name, f.column, f.when))
        self._to: Final = {p: tuple(v) for p, v in to.items()}
        self._unique: Final = {r.name: r.facts.unique for r in db if r.facts.unique}
        self._quiet: Final = {r.name: r.facts.quiet for r in db if r.facts.quiet}
        self._hidden: Final = {r.name: r.facts.hidden for r in db if r.facts.hidden}
        sole: dict[str, tuple[str, str]] = {}
        for r in db:
            child = r.facts.sole_child
            col = next((c for p, c, _w in self._from.get(child, ()) if p == r.name), None) if child else None
            if child and col is not None:
                sole[child] = (r.name, col)               # ребёнок → (родитель, его колонка-ссылка на родителя)
        self._sole: Final = sole
        self.counted: Final = next((r.name for r in db if r.facts.counter), "")
        self._state: Final = {k: t for t, keys in classes.state_decisions() for k in keys}
        self._secret: Final = classes.of_class(SECRET)

    # ── номера и ссылки ──────────────────────────────────────────────────────
    def id_col(self, table: str) -> str:
        """Своя колонка номера строки; пусто — своего номера нет."""
        return self._id.get(table, "")

    def refs_from(self, table: str) -> tuple[tuple[str, str, When], ...]:
        """Ссылки из строк таблицы: (родитель, колонка, условие)."""
        return self._from.get(table, ())

    def refs_to(self, parent: str) -> tuple[tuple[str, str, When], ...]:
        """Ссылки на номер родителя: (таблица, колонка, условие)."""
        return self._to.get(parent, ())

    def ref_col(self, table: str, parent: str, values: Mapping[str, object]) -> str | None:
        """Колонка строки, ссылающаяся на родителя (с условием, действующим в строке)."""
        return next((c for p, c, w in self.refs_from(table) if p == parent and holds(w, values)), None)

    def sole(self, child: str) -> tuple[str, str] | None:
        """Родитель, которого перенос заводит ради единственной строки этой таблицы, и колонка ссылки на него."""
        return self._sole.get(child)

    def unique(self, table: str) -> tuple[tuple[str, ...], ...]:
        return self._unique.get(table, ())

    def quiet(self, table: str) -> tuple[str, ...]:
        return self._quiet.get(table, ())

    def hidden(self, table: str) -> tuple[str, ...]:
        """Колонки, чьи значения не идут в сводку; у ключа состояния — значение всегда."""
        return ("value",) if table == kstate.WIRE else self._hidden.get(table, ())

    def secrets(self, table: str) -> tuple[str, ...]:
        return self._secret.get(table, ())

    def drop_null_secrets(self, table: str, vals: Values) -> Values:
        """Пустой секрет в событии — «не трогать»: у гостевого экземпляра закрытых ключей основы нет."""
        sec = self.secrets(table)
        return {c: v for c, v in vals.items() if not (c in sec and v is None)}

    # ── таблица события ──────────────────────────────────────────────────────
    def state_table(self, key: object) -> str | None:
        """Таблица ключа-решения состояния по реестру сборки; не ключ-решение — `None`."""
        return self._state.get(key) if isinstance(key, str) else None

    def is_decision_key(self, key: object) -> bool:
        return isinstance(key, str) and key in self._state

    def table_of(self, ev: Ev) -> str:
        """Таблица базы события: у ключа состояния имя на проводе — не имя таблицы."""
        if ev.t == kstate.WIRE:
            return self.state_table(ev.k.get("key")) or ""
        return ev.t

    # ── условие строки ───────────────────────────────────────────────────────
    def where(self, k: Values, table: str, *, shared: bool = True) -> tuple[str, list[object]]:
        """Условие по ключу строки (` WHERE …`); у таблицы с местными строками — ещё и «строка общая»: событие не
        правит и не удаляет строку этого хоста, даже назвав её ключ. Ключа нет — пусто."""
        if not k:
            return "", []
        cond = self.classes.rows_sql(table) if shared else ""
        return (" WHERE " + " AND ".join(f"{qname(c)} IS ?" for c in k) + (f" AND {cond}" if cond else ""),
                list(k.values()))

    def make_room(self, cur: sqlite3.Cursor, table: str, k: Values) -> None:
        """Номер строки события занят местной строкой — она уходит на свободный номер (на номера местных строк не
        ссылаются, а строка держателя обязана лечь под своим). Только у таблиц со своим номером и условием общих
        строк; занято общей строкой — не трогать."""
        cond = self.classes.rows_sql(table)
        idc = self.id_col(table)
        if not cond or not idc or k.get(idc) is None:
            return
        t, c = qname(table), qname(idc)
        if cur.execute(f"SELECT 1 FROM main.{t} WHERE {c} = ? AND NOT ({cond})", (k[idc],)).fetchone():
            cur.execute(f"UPDATE main.{t} SET {c} = (SELECT MAX({c}) + 1 FROM main.{t}) WHERE {c} = ?", (k[idc],))

    def counter_args(self, op: str, k: Values) -> bool:
        """Аргументы операции над счётчиками по форме: сброс месяца — метка месяца, сброс периода — номер профиля,
        сложение пары — два номера устройств."""
        if op not in COUNTER_OPS:
            return False
        if op == "month":
            return set(k) == {"month"} and isinstance(k["month"], str) and len(k["month"]) == 7
        if op == "period":
            return set(k) == {"client_id"} and as_int(k["client_id"]) is not None
        return set(k) == {"src", "dst"} and as_int(k["src"]) is not None and as_int(k["dst"]) is not None


# ── схема применителя ────────────────────────────────────────────────────────
class Schema:
    """Таблицы, колонки и первичный ключ базы применителя — читаются по разу на пачку."""

    def __init__(self, con: Con) -> None:
        self._con: Final = con
        self._seen: dict[str, tuple[list[str], set[str]]] = {}
        self._tables: set[str] | None = None

    def tables(self) -> set[str]:
        if self._tables is None:
            self._tables = {str(r[0]) for r in self._con.execute(
                "SELECT name FROM main.sqlite_master WHERE type = 'table'").fetchall()}
        return self._tables

    def of(self, table: str) -> tuple[list[str], set[str]]:
        """(колонки по порядку схемы, колонки первичного ключа); таблицы нет — пусто."""
        if table not in self._seen:
            rows = self._con.execute(f"PRAGMA main.table_info({qname(table)})").fetchall()
            self._seen[table] = ([str(r[1]) for r in rows], {str(r[1]) for r in rows if int(r[5])})
        return self._seen[table]


def fetch(cur: sqlite3.Cursor, sql: str, args: list[object] | tuple[object, ...]) -> Values | None:
    """Одна строка словарём «колонка → значение» — от вида строк соединения не зависит."""
    got = cur.execute(sql, args).fetchone()
    if got is None:
        return None
    names = [d[0] for d in cur.description]
    return {n: got[i] for i, n in enumerate(names)}


# ── ключи состояния: таблица — по реестру сборки ─────────────────────────────
def state_has(cur: sqlite3.Cursor, table: str, key: str) -> bool:
    return cur.execute(f"SELECT 1 FROM main.{qname(table)} WHERE key = ?", (key,)).fetchone() is not None


def state_put(cur: sqlite3.Cursor, table: str, key: str, value: object) -> None:
    """Записать (есть — заменить); значения нет — отказ `NOT NULL`, как у вставки строки без колонки."""
    cur.execute(f"INSERT INTO main.{qname(table)} (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) "
                "DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key, value, str(_CLOCK.moment())))


def state_add(cur: sqlite3.Cursor, table: str, key: str, value: object) -> None:
    """Новый ключ; занят — `sqlite3.IntegrityError`."""
    cur.execute(f"INSERT INTO main.{qname(table)} (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, str(_CLOCK.moment())))


def state_change(cur: sqlite3.Cursor, table: str, key: str, value: object) -> None:
    cur.execute(f"UPDATE main.{qname(table)} SET value = ?, updated_at = ? WHERE key = ?",
                (value, str(_CLOCK.moment()), key))


def state_delete(cur: sqlite3.Cursor, table: str, key: str) -> None:
    cur.execute(f"DELETE FROM main.{qname(table)} WHERE key = ?", (key,))


# ── отложенная проверка ссылок ───────────────────────────────────────────────
class ForeignKeys:
    """Перенос хвоста и откат идут с `PRAGMA defer_foreign_keys = ON` на транзакцию: промежуточное состояние
    одного события (номер, уступленный местной строкой, каскад) ссылками не судится. Каждое событие проверяется
    после себя — по своей таблице и таблицам, которые ссылаются на неё внешним ключом: новое нарушение — событие не
    встало (код `SQLITE_CONSTRAINT_FOREIGNKEY`), остальное идёт. Нарушения, бывшие в базе до начала, не в счёт."""

    def __init__(self, cur: sqlite3.Cursor) -> None:
        self._cur: Final = cur
        if not cur.connection.in_transaction:
            cur.execute("BEGIN")                          # вне транзакции отметка гасла бы на первой же записи
        cur.execute("PRAGMA defer_foreign_keys = ON")
        children: dict[str, set[str]] = {}
        names = [str(r[0]) for r in cur.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")]
        for child in names:
            for fk in cur.execute(f"PRAGMA main.foreign_key_list({qname(child)})").fetchall():
                children.setdefault(str(fk[2]), set()).add(child)
        self._children: Final = children
        self._base: Final = self._counts(None)

    def _counts(self, table: str | None) -> dict[str, int]:
        sql = "PRAGMA main.foreign_key_check" + (f"({qname(table)})" if table else "")
        out: dict[str, int] = {}
        for r in self._cur.execute(sql).fetchall():
            out[str(r[0])] = out.get(str(r[0]), 0) + 1
        return out

    def broken(self, table: str) -> bool:
        """После события по таблице — новое нарушение ссылок."""
        for t in {table, *self._children.get(table, ())}:
            if self._counts(t).get(t, 0) > self._base.get(t, 0):
                return True
        return False


class ForeignKeyBroken(sqlite3.IntegrityError):
    """Событие оставило ссылку на строку, которой нет (отложенная проверка): тот же исход, что отказ ключа."""
    sqlite_errorname = "SQLITE_CONSTRAINT_FOREIGNKEY"


__all__ = ["DEVICE", "DEVICE_PUB", "Ev", "ForeignKeyBroken", "ForeignKeys", "PROFILE", "ROW_OPS", "Rows", "Schema",
           "Values", "as_int", "err_kind", "ev_of", "fetch", "holds", "state_add", "state_change", "state_delete",
           "state_has", "state_put"]
