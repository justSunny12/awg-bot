"""state.py — шов состояния: единственное место, где ключи состояния
(«ключ → строка») превращаются в SQL.

Зачем отдельным местом. Состояние читают и пишут сотни мест, и часть из них —
своим SQL мимо слоя базы (журнал резерва, слияние копий, пакет переезда,
команды терминала). Пока имя таблицы и вид запроса знает каждое такое место,
смена хранилища — правка их всех разом. Здесь они сведены в один набор
операций по соединению и ключу: хранилище меняется правкой этого файла.

Чего шов не делает: соединения не открывает, транзакций не ведёт и ничего не
коммитит — всё это у вызывающего (ядро, оператор всей базы). Соединение —
любое: рабочее, сырое, присоединённая база (`schema`).

Владелец ключа. Каждое обращение по ключу сверяется с реестром владения: у
ключа должна быть запись `state` (или он записан снятым). Ключ без записи вне
строгого режима работает как раньше и один раз попадает в журнал; в строгом —
отказ с именем ключа: строгий режим включает прогон тестов, и весь набор
стережёт «у ключа, который трогает продукт, есть владелец».
"""
from __future__ import annotations

import functools
import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import Final, Iterable, Sequence

from awgbot.proto import owners

from .errors import KernelError

log = logging.getLogger("awgbot.db")

# Таблица базы, где состояние лежит сегодня. Имя встречается только здесь, в DDL
# схемы и в тексте триггеров журнала, который строится по `tables()`.
TABLE: Final = "server_state"
# Имя состояния в ФОРМАТАХ: поле `t` события журнала резерва на проводе и строка
# отчёта слияния. С именем таблицы совпадает исторически и от него не зависит:
# смена хранилища провода не меняет — вторая сторона пары читает прежнее слово.
WIRE: Final = "server_state"

Con = sqlite3.Connection | sqlite3.Cursor


class UnownedKeyError(KernelError):
    """Ключ состояния без записи в реестре владения (строгий режим)."""

    why = "state_unowned"

    def __init__(self, key: str) -> None:
        super().__init__(f"ключ состояния {key!r} без владельца — запиши форму в owners.toml ([state.st_*])")
        self.key = key


# ── таблицы состояния ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class StateTable:
    """Одна таблица состояния и её ключи — для тех, кто работает с базой целиком
    (триггеры журнала, реплика, слияние): им нужен перечень «таблица → чьи ключи»,
    а не один ключ."""
    name: str                                   # таблица базы
    tag: str                                    # её имя в именах триггеров журнала (`jrn_deny_<tag>_i`)
    forms: tuple[str, ...] | None = None        # формы ключей реестра; None — все ключи

    def holds(self, key: str) -> bool:
        if self.forms is None:
            return True
        rec = _find(key)
        return rec is not None and rec.form in self.forms

    def keys_of(self, keys: Iterable[str]) -> tuple[str, ...]:
        """Ключи перечня, которые лежат в этой таблице, — в порядке перечня."""
        return tuple(k for k in keys if self.holds(k))

    def ref(self, schema: str = "") -> str:
        return f"{schema}.{self.name}" if schema else self.name


def tables() -> tuple[StateTable, ...]:
    """Таблицы состояния базы. Сегодня одна — в ней все ключи."""
    return (StateTable(TABLE, "state"),)


def table_names() -> frozenset[str]:
    return frozenset(t.name for t in tables())


def _table(key: str) -> StateTable:
    """Таблица ключа."""
    for t in tables():
        if t.holds(key):
            return t
    raise UnownedKeyError(key)


def _tables_of_prefix(prefix: str) -> tuple[StateTable, ...]:
    """Таблицы, где могут лежать ключи с таким началом."""
    return tuple(t for t in tables() if t.forms is None or t.holds(prefix + "x")
                 or any(_form(f).sample().startswith(prefix) for f in t.forms))


def _form(form: str) -> owners.StateKey:
    """Форма ключа без записи реестра — ради её образца и шаблона."""
    return owners.StateKey(form, "", "", "", "", "")


def event_table(wire_table: str, row_key: dict[str, object]) -> str:
    """Таблица базы для события журнала резерва: у события состояния (`t` равно
    `WIRE`) — таблица его ключа, у прочих — та, что названа в событии. Применитель
    журнала кладёт образ строки общим SQL по имени таблицы; столбцы у таблиц
    состояния одни — `key`, `value`."""
    if wire_table != WIRE:
        return wire_table
    key = row_key.get("key")
    for t in tables():
        if t.forms is None or (isinstance(key, str) and t.holds(key)):
            return t.name
    return TABLE


def present(names: Iterable[str]) -> bool:
    """Есть ли среди таблиц базы таблицы состояния."""
    have = set(names)
    return any(t.name in have for t in tables())


def probe(con: Con, *, schema: str = "") -> None:
    """Таблицы состояния читаются; не база или чужая схема — ошибка sqlite3."""
    for t in tables():
        con.execute(f"SELECT 1 FROM {t.ref(schema)} LIMIT 1").fetchall()


# ── владелец ключа ───────────────────────────────────────────────────────────

_strict = False
_test_keys: frozenset[str] = frozenset()        # допуск прогона: точные имена
_test_heads: tuple[str, ...] = ()               # и начала (запись с «*» в конце)
_warned: set[str] = set()
_WARNED_MAX: Final = 500                       # ключи бывают с номером чата в имени — память не растёт без края
refused: list[str] = []                        # отказы строгого режима: прогон сверяет, что пусто (исключение могли проглотить)


def set_strict(on: bool, test_forms: Iterable[str] = ()) -> None:
    """Строгий режим: ключ без записи реестра — отказ. `test_forms` — ключи,
    которые кладут сами тесты (не продукт): точное имя или начало со «*» в
    конце — уже, чем формы реестра, чтобы допуск не накрыл лишнего. Их задаёт
    только прогон."""
    global _strict, _test_keys, _test_heads
    forms = tuple(test_forms)
    _strict = bool(on)
    _test_keys = frozenset(f for f in forms if not f.endswith("*"))
    _test_heads = tuple(f[:-1] for f in forms if f.endswith("*"))
    _known.cache_clear()
    _find.cache_clear()
    _warned.clear()
    refused.clear()


def is_strict() -> bool:
    return _strict


@functools.lru_cache(maxsize=4096)
def _find(key: str) -> owners.StateKey | None:
    try:
        return owners.load().find_state(key)
    except owners.OwnersError:                   # две формы на ключ — реестр записан неверно: его сторож скажет сам
        return None


@functools.lru_cache(maxsize=4096)
def _known(key: str) -> bool:
    return _find(key) is not None or key in _test_keys \
        or any(len(key) > len(h) and key.startswith(h) for h in _test_heads)


def _unowned(key: str) -> None:
    if _strict:
        refused.append(key)
        raise UnownedKeyError(key)
    if key not in _warned and len(_warned) < _WARNED_MAX:
        _warned.add(key)
        log.warning("состояние: ключ %r без владельца в реестре — работает как раньше", key)


def check(key: str) -> None:
    """Ключ записан в реестре (или допущен прогоном); нет — см. шапку модуля."""
    if not _known(key):
        _unowned(key)


def check_prefix(prefix: str) -> None:
    """Начало ключей: в реестре есть форма с таким началом."""
    if _known(prefix + "x") or any(h.startswith(prefix) for h in (*_test_heads, *_test_keys)) \
            or any(k.sample().startswith(prefix) for k in owners.load().state):
        return
    _unowned(prefix + "*")


# ── один ключ ────────────────────────────────────────────────────────────────

def get(con: Con, key: str, *, schema: str = "") -> str | None:
    """Значение ключа; ключа нет — None."""
    check(key)
    row = con.execute(f"SELECT value FROM {_table(key).ref(schema)} WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def has(con: Con, key: str, *, schema: str = "") -> bool:
    check(key)
    return con.execute(f"SELECT 1 FROM {_table(key).ref(schema)} WHERE key = ?", (key,)).fetchone() is not None


def put(con: Con, key: str, value: str, *, schema: str = "", skip_same: bool = False) -> bool:
    """Записать ключ (есть — заменить значение). `skip_same` — то же значение не
    пишется вовсе: запись того же — это всё равно страница на диск и событие для
    триггеров. Возвращает, была ли запись."""
    check(key)
    ref = _table(key).ref(schema)
    if skip_same:
        row = con.execute(f"SELECT value FROM {ref} WHERE key = ?", (key,)).fetchone()
        if row is not None and row[0] == value:
            return False
    con.execute(f"INSERT INTO {ref} (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    return True


def add(con: Con, key: str, value: str, *, schema: str = "") -> None:
    """Новый ключ; занят — `sqlite3.IntegrityError` (чужое значение не затирается)."""
    check(key)
    con.execute(f"INSERT INTO {_table(key).ref(schema)} (key, value) VALUES (?, ?)", (key, value))


def change(con: Con, key: str, value: str, *, schema: str = "") -> bool:
    """Заменить значение существующего ключа; ключа нет — ничего и False."""
    check(key)
    cur = con.execute(f"UPDATE {_table(key).ref(schema)} SET value = ? WHERE key = ?", (value, key))
    return bool(cur.rowcount)


def delete(con: Con, key: str, *, schema: str = "") -> None:
    check(key)
    con.execute(f"DELETE FROM {_table(key).ref(schema)} WHERE key = ?", (key,))


def value_sql(key: str, *, schema: str = "") -> str:
    """Подзапрос «значение ключа» для вставки в чужой SQL (NULL — ключа нет).
    Ключ — только имя из кода: в текст запроса идёт литералом."""
    check(key)
    if re.fullmatch(r"[a-z][a-z0-9_:]*", key) is None:
        raise ValueError(f"ключ состояния {key!r} литералом в SQL не пишется")
    return f"(SELECT value FROM {_table(key).ref(schema)} WHERE key = '{key}')"


# ── много ключей ─────────────────────────────────────────────────────────────

def _by_table(keys: Iterable[str]) -> list[tuple[StateTable, list[str]]]:
    out: dict[str, tuple[StateTable, list[str]]] = {}
    for key in keys:
        check(key)
        t = _table(key)
        out.setdefault(t.name, (t, []))[1].append(key)
    return list(out.values())


def change_many(con: Con, pairs: Sequence[tuple[str, str]], *, schema: str = "") -> None:
    """Заменить значения существующих ключей: [(ключ, значение)]."""
    by_key = dict(pairs)
    for t, keys in _by_table(by_key):
        con.executemany(f"UPDATE {t.ref(schema)} SET value = ? WHERE key = ?", [(by_key[k], k) for k in keys])


def delete_many(con: Con, keys: Iterable[str], *, schema: str = "") -> None:
    for t, mine in _by_table(keys):
        con.executemany(f"DELETE FROM {t.ref(schema)} WHERE key = ?", [(k,) for k in mine])


def select(con: Con, *, keys: Sequence[str] | None = None, prefix: str | None = None, where: str = "",
           args: Sequence[object] = (), schema: str = "") -> list[tuple[str, str]]:
    """Пары (ключ, значение): по перечню ключей, по началу ключа или все (ни
    того, ни другого). `where` — добавочное условие на столбцы `key` и `value`
    одной строки (с параметрами `args`). Начало сравнивается дословно: «_» и «%»
    в нём — знаки, а не подстановка. Порядок строк не обещан."""
    out: list[tuple[str, str]] = []
    more = f" AND ({where})" if where else ""
    if keys is not None:
        for t, mine in _by_table(keys):
            marks = ",".join("?" * len(mine))
            out += [(r[0], r[1]) for r in con.execute(
                f"SELECT key, value FROM {t.ref(schema)} WHERE key IN ({marks}){more}", (*mine, *args))]
        return out
    if prefix is not None:
        check_prefix(prefix)
        for t in _tables_of_prefix(prefix):
            out += [(r[0], r[1]) for r in con.execute(
                f"SELECT key, value FROM {t.ref(schema)} WHERE substr(key, 1, {len(prefix)}) = ?{more}",
                (prefix, *args))]
        return out
    for t in tables():
        out += [(r[0], r[1]) for r in con.execute(
            f"SELECT key, value FROM {t.ref(schema)} WHERE 1{more}", tuple(args))]
    return out


def all_keys(con: Con, *, schema: str = "") -> list[str]:
    """Все ключи базы — для сторожей состава (реплика)."""
    return [r[0] for t in tables() for r in con.execute(f"SELECT key FROM {t.ref(schema)}")]


def delete_prefix(con: Con, prefix: str, *, schema: str = "") -> None:
    """Убрать все ключи с таким началом (сравнение дословное)."""
    check_prefix(prefix)
    for t in _tables_of_prefix(prefix):
        con.execute(f"DELETE FROM {t.ref(schema)} WHERE substr(key, 1, {len(prefix)}) = ?", (prefix,))


def keep_only(con: Con, keys: Sequence[str], *, schema: str = "") -> None:
    """Оставить в базе только названные ключи — остальное состояние прочь (реплика пакета)."""
    for t in tables():
        mine = t.keys_of(keys)
        marks = ",".join("?" * len(mine))
        con.execute(f"DELETE FROM {t.ref(schema)} WHERE key NOT IN ({marks})", mine)
