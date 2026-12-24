"""state.py — шов состояния: таблица «ключ → строка» одного модуля-владельца.

Модуль получает от ядра объект `State` своей таблицы (`st_<модуль>` по записи `[state.*]`
реестра владения) и ничем другим ключи состояния не читает и не пишет. Ключ не из форм этой
таблицы — `ForeignKeyError` (всегда, не только в строгом режиме): чужое состояние не прочтёт и
не запишет никто, кто знает строку ключа. Ключ без записи реестра — `UnownedKeyError` в
строгом режиме (`Base.strict`), иначе строка ошибки журнала и таблица ядра.

Функции по соединению (`get(con, …)`, `select`, `tables()`, `StateTable`) — **только** операторам
всей базы (резервная копия базы целиком); закрытый перечень их файлов держит сторож
`tests5/arch/test_state_seam.py`. Чтений базы прежней раскладки среди них нет: базу прежней
линии ядро не открывает. Короткое имя ключа бывает у нескольких таблиц (`seen` у модулей шлюза):
функции по соединению такой ключ без таблицы не разбирают (`OwnersError`) — им нужны ключи
сервера, где имена единственны.

Где ключ лежит: строка — ключ, значение и время последней записи (`updated_at` ставит шов). Ключ и значение — дословно те, что называет вызывающий.
"""
from __future__ import annotations

import functools
import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any, Final, Iterable, Sequence

from awgbot.proto import owners

from .clock import Clock
from .db import Kernel
from .errors import KernelError

log = logging.getLogger("awgbot.db")

_WARNED_MAX: Final = 500                # ключи бывают с номером чата в имени — память не растёт без края


class UnownedKeyError(KernelError):
    """Ключ состояния без записи в реестре владения (строгий режим). `key` — сам ключ."""

    why = "state_unowned"

    def __init__(self, key: str) -> None:
        super().__init__(f"ключ состояния {key!r} без владельца — запиши форму в owners.toml ([state.st_*])")
        self.key = key

    key: str


class ForeignKeyError(KernelError):
    """Ключ состояния не этой таблицы: модуль обратился к чужому состоянию. `key` — ключ (у начала
    ключей — с `*`), `table` — таблица того `State`, у которого его спросили."""

    why = "state_foreign"

    def __init__(self, key: str, table: str) -> None:
        super().__init__(f"ключ состояния {key!r} — не этой таблицы ({table})")
        self.key = key
        self.table = table

    key: str
    table: str


_CLOCK: Final = Clock()                 # функциям по соединению: часов им не дают, у них настоящие


def _now() -> str:
    """Момент записи строкой базы: до секунд, в поясе хранения."""
    return str(_CLOCK.moment())


class State:
    """Таблица состояния одного владельца. Транзакций не ведёт: пишет в транзакции
    вызывающего, а вне её — открывает свою под именем владельца таблицы (`Kernel.tx(owner=…)`).
    Вид записи ключа — по реестру, в чьей бы транзакции она ни шла: ключ-данные записи реестра
    (`data = [...]`) — «данные», прочие — «счётчики» (рамка `tx(counters=…)` ядра).
    Ключ-секрет записи реестра (`secret = [...]`) в строки журнала не попадает."""

    def __init__(self, kernel: Kernel, table: str, *, owner: str, strict: bool = False,
                 clock: Clock | None = None) -> None:
        """`table` — `st_<модуль>`; `owner` — имя модуля для `Commit.owners`; `clock` — часы модуля
        (`Base.clock`): по ним `updated_at` (не названы — настоящие)."""
        if table not in table_names():
            raise KernelError(f"таблицы состояния {table!r} нет в реестре владения")
        self._kernel: Final = kernel
        self._clock: Final = clock if clock is not None else _CLOCK
        self._table: Final = table
        self._owner: Final = owner
        self._strict: Final = strict
        self._warned: set[str] = set()

    def _stamp(self) -> str:
        return str(self._clock.moment())

    # ── ключ ─────────────────────────────────────────────────────────────────

    def _home(self, key: str) -> tuple[str, bool]:
        """Таблица ключа и ключ ли это данных; чужой — `ForeignKeyError`, без записи — по режиму."""
        reg = owners.load()
        rec = reg.find_state(key, table=self._table)
        if rec is not None:
            return self._table, rec.data
        try:
            other = reg.find_state(key)
        except owners.OwnersError:                     # записан у нескольких чужих таблиц
            raise ForeignKeyError(key, self._table) from None
        if other is not None:
            raise ForeignKeyError(key, self._table)
        if self._strict:
            raise UnownedKeyError(key)
        if key not in self._warned and len(self._warned) < _WARNED_MAX:
            self._warned.add(key)
            log.error("состояние: ключ %r без владельца в реестре — лежит в таблице ядра %s", key, FALLBACK)
        return FALLBACK, False

    def _prefix_home(self, prefix: str) -> str:
        """Таблица ключей с началом `prefix`: своя, если у неё есть форма с таким началом."""
        reg = owners.load()
        forms = reg.state_forms(table=self._table)
        if any(may_start(form, prefix) for form in forms):
            return self._table
        foreign = [k.table for k in reg.state if k.table and k.table != self._table and may_start(k.form, prefix)]
        if foreign:
            raise ForeignKeyError(prefix + "*", self._table)
        if self._strict:
            raise UnownedKeyError(prefix + "*")
        return FALLBACK

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, key: str) -> str | None:
        """Значение ключа; нет — `None`."""
        table, _ = self._home(key)
        row = self._kernel.conn().execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def has(self, key: str) -> bool:
        table, _ = self._home(key)
        return self._kernel.conn().execute(f"SELECT 1 FROM {table} WHERE key = ?", (key,)).fetchone() is not None

    def select(self, prefix: str) -> dict[str, str]:
        """Ключи с началом `prefix` (форма с `N` или `*` реестра) и их значения."""
        table = self._prefix_home(prefix)
        rows = self._kernel.conn().execute(
            f"SELECT key, value FROM {table} WHERE substr(key, 1, {len(prefix)}) = ?", (prefix,)).fetchall()
        return {str(r[0]): str(r[1]) for r in rows}

    def parsed(self, key: str) -> Any:
        """Значение ключа как JSON; ключа нет, значение пусто или не разбирается — `None` (JSON-значение
        `null` — тоже `None`): «не узнать», вид значения судит вызывающий. Чужой ключ и ключ без владельца —
        как у `get`."""
        raw = self.get(key)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def obj(self, key: str) -> dict[str, Any]:
        """Объект JSON; нет, пусто, не разбирается или не объект — пустой. Каждый вызов — новый словарь:
        вызывающие правят его на месте и пишут обратно."""
        got = self.parsed(key)
        return got if isinstance(got, dict) else {}

    def arr(self, key: str) -> list[Any]:
        """Список JSON; нет, пусто, не разбирается или не список — пустой."""
        got = self.parsed(key)
        return got if isinstance(got, list) else []

    # ── запись ───────────────────────────────────────────────────────────────

    def _exec(self, data: bool, statement: str, args: tuple[object, ...]) -> int:
        with self._kernel.tx(owner=self._owner, counters=not data) as cur:
            cur.execute(statement, args)
            return int(cur.rowcount)

    def put(self, key: str, value: str, *, skip_same: bool = False) -> bool:
        """Записать; ответ — была ли запись (`skip_same` — то же значение не пишется: запись того же —
        это всё равно страница на диск и событие для триггеров)."""
        table, data = self._home(key)
        if skip_same:
            row = self._kernel.conn().execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()
            if row is not None and row[0] == value:
                return False
        self._exec(data, f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) "
                            "DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                   (key, value, self._stamp()))
        return True

    def add(self, key: str, value: str) -> None:
        """Записать новый ключ; занят — `sqlite3.IntegrityError` (жребий «кто первый»)."""
        table, data = self._home(key)
        self._exec(data, f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?)",
                   (key, value, self._stamp()))

    def change(self, key: str, value: str) -> bool:
        """Переписать, только если ключ есть; ответ — был ли."""
        table, data = self._home(key)
        return self._exec(data, f"UPDATE {table} SET value = ?, updated_at = ? WHERE key = ?",
                          (value, self._stamp(), key)) > 0

    def delete(self, key: str) -> None:
        table, data = self._home(key)
        self._exec(data, f"DELETE FROM {table} WHERE key = ?", (key,))

    def delete_prefix(self, prefix: str) -> None:
        table = self._prefix_home(prefix)
        data = any(k.data for k in owners.load().state if k.table == table and may_start(k.form, prefix))
        self._exec(data, f"DELETE FROM {table} WHERE substr(key, 1, {len(prefix)}) = ?", (prefix,))


# ── операторам всей базы: функции по соединению ──────────────────────────────

# Таблица ключей без своей: ключ без записи реестра (вне строгого режима), снятый.
FALLBACK: Final = "st_kernel"

Con = sqlite3.Connection | sqlite3.Cursor


@dataclass(frozen=True)
class StateTable:
    """Одна таблица состояния и её ключи — для тех, кто работает с базой целиком: им нужен перечень
    «таблица → чьи ключи», а не один ключ."""
    name: str                                   # таблица базы
    forms: tuple[str, ...] = ()                 # формы ключей реестра

    def holds(self, key: str) -> bool:
        return _home(key) == self.name

    def keys_of(self, keys: Iterable[str]) -> tuple[str, ...]:
        """Ключи перечня, которые лежат в этой таблице, — в порядке перечня."""
        return tuple(k for k in keys if self.holds(k))

    def ref(self, schema: str = "") -> str:
        return f"{schema}.{self.name}" if schema else self.name


@functools.lru_cache(maxsize=1)
def tables() -> tuple[StateTable, ...]:
    """Таблицы состояния базы — записи `state` реестра владения, по порядку записи."""
    reg = owners.load()
    out = tuple(StateTable(rec.name, reg.state_forms(table=rec.name)) for rec in reg.of_kind("state"))
    if FALLBACK not in {t.name for t in out}:
        raise owners.OwnersError(f"в реестре нет записи [state.{FALLBACK}] — ключам без своей таблицы некуда лечь")
    return out


@functools.lru_cache(maxsize=1)
def table_names() -> frozenset[str]:
    return frozenset(t.name for t in tables())


@functools.lru_cache(maxsize=1)
def _by_name() -> dict[str, StateTable]:
    return {t.name: t for t in tables()}


@functools.lru_cache(maxsize=4096)
def _find(key: str) -> owners.StateKey | None:
    """Запись ключа по всем таблицам; ключ, записанный у нескольких, — `OwnersError` (см. шапку)."""
    return owners.load().find_state(key)


def _home(key: str) -> str:
    """Имя таблицы ключа: по записи реестра; без записи и у снятого — таблица ядра."""
    rec = _find(key)
    return rec.table if rec is not None and rec.table else FALLBACK


def _table(key: str) -> StateTable:
    return _by_name()[_home(key)]


def may_start(form: str, prefix: str) -> bool:
    """Ключ формы `form` может начинаться с `prefix`: у формы такое постоянное начало, либо её
    постоянное начало короче и остаток — переменная часть (`N`, `*`)."""
    cut = min((i for i in (form.find("N"), form.find("*")) if i >= 0), default=-1)
    head, open_end = (form, False) if cut < 0 else (form[:cut], True)
    return head.startswith(prefix) or (open_end and prefix.startswith(head))


@functools.lru_cache(maxsize=1024)
def _tables_of_prefix(prefix: str) -> tuple[StateTable, ...]:
    """Таблицы, где могут лежать ключи с таким началом; таблица ядра — всегда: в ней ключи без формы."""
    return tuple(t for t in tables() if t.name == FALLBACK or any(may_start(f, prefix) for f in t.forms))


def present(names: Iterable[str]) -> bool:
    """Есть ли среди таблиц базы все таблицы состояния."""
    have = set(names)
    return all(t.name in have for t in tables())


def probe(con: Con, *, schema: str = "") -> None:
    """Таблицы состояния читаются; не база или чужая схема — ошибка sqlite3."""
    for t in tables():
        con.execute(f"SELECT 1 FROM {t.ref(schema)} LIMIT 1").fetchall()


_warned: set[str] = set()


def _unowned(key: str) -> None:
    if key not in _warned and len(_warned) < _WARNED_MAX:
        _warned.add(key)
        log.error("состояние: ключ %r без владельца в реестре — лежит в таблице ядра %s", key, FALLBACK)


def check(key: str) -> None:
    """Ключ записан в реестре; нет — строка ошибки журнала (строгость — у `State`)."""
    if _find(key) is None:
        _unowned(key)


def _check_prefix(prefix: str) -> None:
    """Начало ключей: в реестре есть форма с таким началом."""
    if not any(may_start(k.form, prefix) for k in owners.load().state):
        _unowned(prefix + "*")


def get(con: Con, key: str, *, schema: str = "") -> str | None:
    """Значение ключа; ключа нет — None."""
    check(key)
    row = con.execute(f"SELECT value FROM {_table(key).ref(schema)} WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def has(con: Con, key: str, *, schema: str = "") -> bool:
    check(key)
    return con.execute(f"SELECT 1 FROM {_table(key).ref(schema)} WHERE key = ?", (key,)).fetchone() is not None


def put(con: Con, key: str, value: str, *, schema: str = "", skip_same: bool = False) -> bool:
    """Записать ключ (есть — заменить значение); `skip_same` — то же значение не пишется вовсе.
    Возвращает, была ли запись."""
    check(key)
    ref = _table(key).ref(schema)
    if skip_same:
        row = con.execute(f"SELECT value FROM {ref} WHERE key = ?", (key,)).fetchone()
        if row is not None and row[0] == value:
            return False
    con.execute(f"INSERT INTO {ref} (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) "
                "DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at", (key, value, _now()))
    return True


def add(con: Con, key: str, value: str, *, schema: str = "") -> None:
    """Новый ключ; занят — `sqlite3.IntegrityError` (чужое значение не затирается)."""
    check(key)
    con.execute(f"INSERT INTO {_table(key).ref(schema)} (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, _now()))


def change(con: Con, key: str, value: str, *, schema: str = "") -> bool:
    """Заменить значение существующего ключа; ключа нет — ничего и False."""
    check(key)
    cur = con.execute(f"UPDATE {_table(key).ref(schema)} SET value = ?, updated_at = ? WHERE key = ?",
                      (value, _now(), key))
    return bool(cur.rowcount)


def delete(con: Con, key: str, *, schema: str = "") -> None:
    check(key)
    con.execute(f"DELETE FROM {_table(key).ref(schema)} WHERE key = ?", (key,))


def _by_table(keys: Iterable[str]) -> list[tuple[StateTable, list[str]]]:
    out: dict[str, tuple[StateTable, list[str]]] = {}
    for key in keys:
        check(key)
        t = _table(key)
        out.setdefault(t.name, (t, []))[1].append(key)
    return list(out.values())


def select(con: Con, *, keys: Sequence[str] | None = None, prefix: str | None = None, where: str = "",
           args: Sequence[object] = (), schema: str = "") -> list[tuple[str, str]]:
    """Пары (ключ, значение): по перечню ключей, по началу ключа или все. `where` — добавочное
    условие на столбцы `key` и `value` одной строки (с параметрами `args`). Начало сравнивается
    дословно: «_» и «%» в нём — знаки, а не подстановка. Порядок строк не обещан."""
    out: list[tuple[str, str]] = []
    more = f" AND ({where})" if where else ""
    if keys is not None:
        for t, mine in _by_table(keys):
            marks = ",".join("?" * len(mine))
            out += [(r[0], r[1]) for r in con.execute(
                f"SELECT key, value FROM {t.ref(schema)} WHERE key IN ({marks}){more}", (*mine, *args))]
        return out
    if prefix is not None:
        _check_prefix(prefix)
        for t in _tables_of_prefix(prefix):
            out += [(r[0], r[1]) for r in con.execute(
                f"SELECT key, value FROM {t.ref(schema)} WHERE substr(key, 1, {len(prefix)}) = ?{more}",
                (prefix, *args))]
        return out
    for t in tables():
        out += [(r[0], r[1]) for r in con.execute(f"SELECT key, value FROM {t.ref(schema)} WHERE 1{more}",
                                                  tuple(args))]
    return out


def delete_prefix(con: Con, prefix: str, *, schema: str = "") -> None:
    """Убрать все ключи с таким началом (сравнение дословное)."""
    _check_prefix(prefix)
    for t in _tables_of_prefix(prefix):
        con.execute(f"DELETE FROM {t.ref(schema)} WHERE substr(key, 1, {len(prefix)}) = ?", (prefix,))


def strip_out(con: Con) -> None:
    """Что в снимок базы не идёт — ровно по реестру владения (`backup = "out"`): ключи состояния, семейства
    ключей и таблицы. Таблицы, которой в базе нет (модуля нет в этой роли сборки), — мимо: это решает перечень
    таблиц самой базы, а не отказ запроса. Транзакцию коммитит вызывающий."""
    reg = owners.load()
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for t in tables():
        if t.name not in have:
            continue
        keys = [str(r[0]) for r in con.execute(f"SELECT key FROM {t.ref()}")]
        # ключ судится записью своей таблицы: короткое имя бывает у нескольких (`seen` модулей шлюза)
        out = [k for k in keys if (rec := reg.find_state(k, table=t.name)) is not None and rec.backup == "out"]
        con.executemany(f"DELETE FROM {t.ref()} WHERE key = ?", [(k,) for k in out])
    for prefix in reg.state_prefixes(backup="out"):
        delete_prefix(con, prefix)
    for table in reg.tables(backup="out"):
        if table in have:
            con.execute(f"DELETE FROM {table}")


def _kept_rec(key: str, table: str, nums: set[int] | None) -> bool:
    """Ключ таблицы `table` возврат оставляет нынешним (`rollback = "current"`); с номером — только из `nums`."""
    rec = owners.load().find_state(key, table=table)
    if rec is None or rec.rollback != "current" or not rec.pattern().fullmatch(key):
        return False
    if nums is None or "N" not in rec.form:
        return True
    head, tail = rec.form.split("N", 1)
    digits = key[len(head):len(key) - len(tail)] if tail else key[len(head):]
    return digits.isdigit() and int(digits) in nums


def _kept_keys(con: Con, nums: set[int] | None) -> dict[str, list[str]]:
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    out: dict[str, list[str]] = {}
    for t in tables():
        if t.name not in have or not any(k.table == t.name and k.rollback == "current" for k in owners.load().state):
            continue
        keys = [str(r[0]) for r in con.execute(f"SELECT key FROM {t.ref()}")]
        if mine := [k for k in keys if _kept_rec(k, t.name, nums)]:
            out[t.name] = mine
    return out


def kept(con: Con) -> dict[str, dict[str, str]]:
    """Возврат на прежнюю версию, до подмены кода: ключи нынешней базы, которые возврат оставляет нынешними
    (`rollback = "current"` реестра), — «таблица → ключ → значение»."""
    out: dict[str, dict[str, str]] = {}
    for table, keys in _kept_keys(con, None).items():
        marks = ",".join("?" * len(keys))
        out[table] = {str(k): str(v) for k, v in con.execute(
            f"SELECT key, value FROM {table} WHERE key IN ({marks})", keys)}
    return out


def keep_put(con: Con, got: dict[str, dict[str, str]], *, numbers: Iterable[int] | None = None) -> None:
    """После возврата базы: такие ключи возвращённой базы прочь, затем нынешние из `got` (`kept`) — ключа, которого
    сейчас нет, нет и в возвращённой. Ключ с номером — только номеров `numbers` (`None` — всех): слот, которого
    в одной из баз нет, остаётся, каким его знает возвращённая. Таблица, которой в базе нет, ключ не своей таблицы
    или не той формы — мимо. Транзакцию коммитит вызывающий."""
    nums = None if numbers is None else {int(n) for n in numbers}
    for table, keys in _kept_keys(con, nums).items():
        con.executemany(f"DELETE FROM {table} WHERE key = ?", [(k,) for k in keys])
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table, values in got.items():
        if table not in table_names() or table not in have:
            continue
        for key, value in values.items():
            if _kept_rec(str(key), table, nums):
                con.execute(f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) "
                            "DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                            (str(key), str(value), _now()))


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва). Одно тело на
    все хранилища модулей: правило «чья таблица» — ядра, а не модуля; владельца без таблицы в реестре нет —
    `StopIteration` (сборка с таким модулем не поднимется)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


__all__ = ["Con", "FALLBACK", "ForeignKeyError", "State", "StateTable", "UnownedKeyError", "add", "change", "check",
           "delete", "delete_prefix", "get", "has", "may_start", "present", "probe", "put", "select", "strip_out",
           "table_names", "table_of", "tables"]
