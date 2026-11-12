"""owners.py — загрузчик реестра владения (`owners.toml`).

Один источник для сторожей, прав классов клиентов core и диспетчера агента.
Формат проверяется при загрузке целиком: неизвестный вид, лишнее поле, имя
владельца не по форме — `OwnersError` с местом.

Ключи состояния записаны видом `state`: таблица владельца и формы её ключей. Форма — имя ключа; `N` в ней — номер (цифры),
`*` в конце — любой хвост. Поля `jrn`, `backup`, `replica` — строкой на все
ключи записи или таблицей «форма = значение» с умолчанием `"*"`; уточнение
стоит только у точного имени: по нему пишутся условия SQL.

Поле `rows` таблицы базы — какие её строки общие для пары серверов: «колонка =
[значения]». Из него строят условие строки и SQL (триггеры журнала, очистка
реплики), и разбор образа события — поэтому имя колонки и значения проверяются
по форме здесь: в текст запроса они идут литералами.
"""
from __future__ import annotations

import fnmatch
import functools
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Mapping

PATH: Final[Path] = Path(__file__).with_name("owners.toml")

PARTS: Final = ("core", "agent", "bot")
# вид ресурса → допустимые поля записи
KINDS: Final[dict[str, frozenset[str]]] = {
    "db": frozenset({"owner", "reads", "jrn", "backup", "replica", "rows"}),
    "file": frozenset({"owner", "reads"}),
    "unit": frozenset({"owner", "reads"}),
    "nft": frozenset({"owner", "reads"}),
    "netns": frozenset({"owner", "reads"}),
    "iface": frozenset({"owner", "reads", "grant"}),
    "conf": frozenset({"owner", "reads"}),
    "sock": frozenset({"owner", "reads"}),
    "user": frozenset({"owner", "reads"}),
    "job": frozenset({"owner"}),
    "op": frozenset({"owner", "clients"}),
    "tool": frozenset({"part"}),
    "state": frozenset({"owner", "reads", "keys", "jrn", "backup", "replica"}),
}
# записи без владельца: начала ключей состояния с правилом на всё семейство и снятые ключи
RULES: Final[dict[str, frozenset[str]]] = {
    "stateprefix": frozenset({"backup", "replica"}),
    "retired": frozenset({"keys", "backup"}),
}
# классы данных журнала резерва — те же слова, что в классах журнала (agent/reserve/journal/store/classes)
JRN: Final = ("решение", "маска", "секрет", "счётчик", "история", "хост", "местное")
# поле ключа состояния → значения; первое — когда поле не записано
STATE_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "jrn": ("местное", "решение", "хост"),
    # восстановление копии: по линии базы / из копии / сбросить / текущее на любой линии / фраза;
    # out — в копию ключ не идёт вовсе: снимок базы для копии его вырезает
    "backup": ("line", "copy", "reset", "current", "phrase", "out"),
    "replica": ("out", "in"),
}
PREFIX_FIELDS: Final[dict[str, tuple[str, ...]]] = {"backup": ("current", "out"), "replica": ("never",)}
# класса «сервер по каналу» нет: сервер для шлюза не клиент API, канал конфигурации — не транспорт
NO_CLASSES: Final = frozenset({"server", "link"})
_MODULE = re.compile(r"(core|agent|bot)(\.[a-z][a-z0-9_]*){0,4}")
_CLASS = re.compile(r"[a-z][a-z0-9_]{0,15}")
_OP = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}")
_ST_TABLE = re.compile(r"st_[a-z][a-z0-9_]*")
_FORM = re.compile(r"[a-z][a-z0-9_:N]*\*?")
_PREFIX = re.compile(r"[a-z][a-z0-9_:]*")
_COLUMN = re.compile(r"[a-z][a-z0-9_]*")
_ROW_VALUE = re.compile(r"[a-z][a-z0-9_]*")


class OwnersError(ValueError):
    """Реестр владения записан не по форме."""


@dataclass(frozen=True)
class Record:
    kind: str
    name: str
    owner: str                                              # у `tool` — часть
    reads: tuple[str, ...] = ()
    clients: frozenset[str] = frozenset()                   # op: классы клиентов
    grants: Mapping[str, tuple[str, ...]] = field(default_factory=dict)   # iface: класс → команды core
    data: Mapping[str, Any] = field(default_factory=dict)   # db, state: jrn, backup, replica — как записаны
    rows: Mapping[str, tuple[str, ...]] = field(default_factory=dict)     # db: колонка → значения общих строк

    @property
    def part(self) -> str:
        return self.owner.split(".", 1)[0]


@dataclass(frozen=True)
class StateKey:
    """Форма ключа состояния: чья и что с ней делают журнал, копия и реплика."""
    form: str
    table: str                                              # таблица владельца; у снятого — ""
    owner: str                                              # у снятого — ""
    jrn: str
    backup: str
    replica: str
    retired: bool = False                                   # писателя нет: ключ лежит только в старых базах

    @property
    def exact(self) -> bool:
        return "N" not in self.form and not self.form.endswith("*")

    def pattern(self) -> re.Pattern[str]:
        tail = self.form.endswith("*")
        body = self.form[:-1] if tail else self.form
        return re.compile("".join("[0-9]+" if ch == "N" else re.escape(ch) for ch in body) + (".+" if tail else ""))

    def sample(self) -> str:
        """Настоящий ключ этой формы — им проверяется, что формы не пересекаются."""
        return self.form.replace("N", "1").replace("*", "x")


@dataclass(frozen=True)
class Prefix:
    """Начало ключей состояния с правилом на всё семейство, включая ещё не заведённые ключи."""
    name: str
    backup: str = ""
    replica: str = ""


def _names(value: object, where: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) and pattern.fullmatch(x) for x in value):
        raise OwnersError(f"{where}: нужен список имён")
    if len(set(value)) != len(value):
        raise OwnersError(f"{where}: повтор в списке")
    return tuple(value)


def _record(kind: str, name: str, body: object) -> Record:
    where = f'[{kind}."{name}"]'
    if not isinstance(body, dict):
        raise OwnersError(f"{where}: запись — таблица")
    extra = set(body) - KINDS[kind]
    if extra:
        raise OwnersError(f"{where}: лишнее поле {sorted(extra)[0]!r}")
    if not name or name != name.strip():
        raise OwnersError(f"{where}: пустое имя ресурса")
    if kind == "tool":
        part = body.get("part")
        if part not in PARTS:
            raise OwnersError(f"{where}: part — одна из {', '.join(PARTS)}")
        return Record(kind, name, str(part))
    owner = body.get("owner")
    if not isinstance(owner, str) or _MODULE.fullmatch(owner) is None:
        raise OwnersError(f"{where}: owner — модуль с частью впереди (agent.reserve)")
    reads = _names(body.get("reads", []), f"{where}.reads", _MODULE)
    if owner in reads:
        raise OwnersError(f"{where}.reads: владелец читает и так")
    clients = frozenset(_names(body.get("clients", []), f"{where}.clients", _CLASS))
    if clients & NO_CLASSES:
        raise OwnersError(f"{where}.clients: класса {sorted(clients & NO_CLASSES)[0]!r} не бывает")
    if kind == "op" and (not clients or _OP.fullmatch(name) is None):
        raise OwnersError(f"{where}: операции нужны имя «модуль.метод» и clients")
    grants: dict[str, tuple[str, ...]] = {}
    raw_grants = body.get("grant", {})
    if not isinstance(raw_grants, dict):
        raise OwnersError(f"{where}.grant: таблица «класс = [команды]»")
    for cls, ops in raw_grants.items():
        if _CLASS.fullmatch(cls) is None or cls in NO_CLASSES:
            raise OwnersError(f"{where}.grant: класс {cls!r}")
        grants[cls] = _names(ops, f"{where}.grant.{cls}", _OP)
    data = {key: body[key] for key in ("jrn", "backup", "replica") if key in body}
    for key, value in data.items():
        if not isinstance(value, (str, dict)):
            raise OwnersError(f"{where}.{key}: строка или таблица")
    jrn = data.get("jrn")
    if kind == "db" and jrn is not None:
        if any(cls not in JRN for cls in (jrn.values() if isinstance(jrn, dict) else (jrn,))):
            raise OwnersError(f"{where}.jrn: класс — один из {', '.join(JRN)}")
    if kind == "state" and _ST_TABLE.fullmatch(name) is None:
        raise OwnersError(f"{where}: имя — таблица состояния (st_reserve)")
    return Record(kind, name, owner, reads, clients, grants, data, _rows(body.get("rows", {}), where))


def _rows(value: object, where: str) -> dict[str, tuple[str, ...]]:
    """Условие общих строк таблицы: колонка → непустой перечень значений."""
    if not isinstance(value, dict):
        raise OwnersError(f"{where}.rows: таблица «колонка = [значения]»")
    out: dict[str, tuple[str, ...]] = {}
    for column, values in value.items():
        if _COLUMN.fullmatch(column) is None:
            raise OwnersError(f"{where}.rows: имя колонки {column!r}")
        if not isinstance(values, list) or not values:
            raise OwnersError(f"{where}.rows.{column}: нужен непустой список значений")
        out[column] = _names(values, f"{where}.rows.{column}", _ROW_VALUE)
    return out


def _by_form(body: Mapping[str, object], fld: str, forms: tuple[str, ...], where: str) -> dict[str, str]:
    """Значение поля у каждой формы записи: строка — всем, таблица — названным, прочим `"*"` или умолчание."""
    allowed = STATE_FIELDS[fld]
    raw = body.get(fld, allowed[0])
    spec: dict[object, object] = dict(raw) if isinstance(raw, dict) else {"*": raw}
    for form, value in spec.items():
        if value not in allowed:
            raise OwnersError(f"{where}.{fld}: значение — одно из {', '.join(allowed)}")
        if form != "*" and form not in forms:
            raise OwnersError(f"{where}.{fld}: формы {form!r} нет в keys")
    rest = spec.get("*", allowed[0])
    out = {form: str(spec.get(form, rest)) for form in forms}
    for form, value in out.items():
        if value != allowed[0] and ("N" in form or form.endswith("*")):
            raise OwnersError(f"{where}.{fld}: уточнение стоит у точного имени, {form!r} — форма с маской")
    return out


def _state_keys(where: str, body: Mapping[str, object], table: str, owner: str) -> list[StateKey]:
    """Формы записи `state` или перечня снятых (у них владельца и таблицы нет)."""
    value = body.get("keys")
    if not isinstance(value, list) or not value:
        raise OwnersError(f"{where}.keys: нужен непустой список форм ключей")
    forms = _names(value, f"{where}.keys", _FORM)
    cols = {fld: _by_form(body, fld, forms, where) for fld in STATE_FIELDS}
    return [StateKey(f, table, owner, cols["jrn"][f], cols["backup"][f], cols["replica"][f], retired=not owner)
            for f in forms]


def _rules(kind: str, items: Mapping[str, object]) -> tuple[list[StateKey], list[Prefix]]:
    keys: list[StateKey] = []
    prefixes: list[Prefix] = []
    for name, body in items.items():
        where = f'[{kind}."{name}"]'
        if not isinstance(body, dict):
            raise OwnersError(f"{where}: запись — таблица")
        extra = set(body) - RULES[kind]
        if extra:
            raise OwnersError(f"{where}: лишнее поле {sorted(extra)[0]!r}")
        if kind == "retired":
            if name != "state":
                raise OwnersError(f"{where}: снятые записаны только для ключей состояния — [retired.state]")
            keys += _state_keys(where, body, "", "")
            continue
        if _PREFIX.fullmatch(name) is None or not body:
            raise OwnersError(f"{where}: нужны начало ключа и правило")
        for fld, value in body.items():
            if value not in PREFIX_FIELDS[fld]:
                raise OwnersError(f"{where}.{fld}: значение — одно из {', '.join(PREFIX_FIELDS[fld])}")
        prefixes.append(Prefix(name, str(body.get("backup", "")), str(body.get("replica", ""))))
    return keys, prefixes


class Registry:
    def __init__(self, records: tuple[Record, ...], state: tuple[StateKey, ...] = (),
                 prefixes: tuple[Prefix, ...] = ()) -> None:
        self.records: Final = records
        self.state: Final = state                           # по порядку записи: из него выводятся перечни
        self.prefixes: Final = prefixes
        self._index: Final = {(r.kind, r.name): r for r in records}
        self._exact: Final = {k.form: k for k in state if k.exact}
        self._masks: Final = tuple((k.pattern(), k) for k in state if not k.exact)
        seen: set[str] = set()
        for key in state:
            if key.form in seen:
                raise OwnersError(f"форма ключа состояния {key.form!r} записана дважды — у ключа один владелец")
            seen.add(key.form)
        for key in state:
            if self.find_state(key.sample()) is not key:
                raise OwnersError(f"форма ключа состояния {key.form!r} пересекается с другой")
            barred = [p.name for p in prefixes if p.replica == "never" and key.sample().startswith(p.name)]
            if barred and key.replica == "in":
                raise OwnersError(f"ключ состояния {key.form!r} едет в реплику, а начало {barred[0]!r} не едет никогда")

    def of_kind(self, kind: str) -> tuple[Record, ...]:
        return tuple(r for r in self.records if r.kind == kind)

    def find(self, kind: str, name: str) -> Record | None:
        """Запись ресурса: точное имя, иначе самая длинная подходящая маска."""
        exact = self._index.get((kind, name))
        if exact is not None:
            return exact
        masks = [r for r in self.of_kind(kind) if "*" in r.name and fnmatch.fnmatchcase(name, r.name)]
        if not masks:
            return None
        longest = max(len(r.name) for r in masks)
        best = [r for r in masks if len(r.name) == longest]
        if len(best) > 1:
            raise OwnersError(f'{kind} "{name}": подходят маски {sorted(r.name for r in best)} — у ресурса один владелец')
        return best[0]

    def may_touch(self, module: str, kind: str, name: str) -> bool:
        """Вправе ли модуль называть ресурс: владелец, его подмодуль или названный в `reads`."""
        rec = self.find(kind, name)
        if rec is None:
            return False
        return any(module == m or module.startswith(m + ".") for m in (rec.owner, *rec.reads))

    def op_clients(self, module: str) -> dict[str, frozenset[str]]:
        """Классы клиентов операций модуля — для `Dispatcher.add(module, …, clients=…)`."""
        return {r.name: r.clients for r in self.of_kind("op") if r.name.rpartition(".")[0] == module}

    def find_state(self, key: str) -> StateKey | None:
        """Запись настоящего ключа состояния: точное имя, иначе единственная подходящая форма."""
        exact = self._exact.get(key)
        if exact is not None:
            return exact
        found = [k for pattern, k in self._masks if pattern.fullmatch(key)]
        if len(found) > 1:
            raise OwnersError(
                f"ключ состояния {key!r}: подходят формы {sorted(k.form for k in found)} — у ключа один владелец")
        return found[0] if found else None

    def state_forms(self, *, jrn: str | None = None, backup: str | None = None, replica: str | None = None,
                    table: str | None = None, retired: bool | None = None) -> tuple[str, ...]:
        """Формы ключей состояния по полям, по порядку записи; без условий — все, со снятыми."""
        return tuple(k.form for k in self.state
                     if (jrn is None or k.jrn == jrn) and (backup is None or k.backup == backup)
                     and (replica is None or k.replica == replica) and (table is None or k.table == table)
                     and (retired is None or k.retired == retired))

    def state_prefixes(self, *, backup: str | None = None, replica: str | None = None) -> tuple[str, ...]:
        """Начала ключей состояния с правилом на семейство, по порядку записи."""
        return tuple(p.name for p in self.prefixes
                     if (backup is None or p.backup == backup) and (replica is None or p.replica == replica))

    def rows(self, table: str) -> Mapping[str, tuple[str, ...]]:
        """Условие общих строк таблицы базы: колонка → значения; пусто — общие все строки."""
        rec = self._index.get(("db", table))
        return rec.rows if rec is not None else {}

    def tables(self, fld: str, value: str, part: str | None = None) -> tuple[str, ...]:
        """Таблицы базы, у которых поле (при `part` — часть поля-таблицы) равно `value`, по порядку записи."""
        out: list[str] = []
        for rec in self.of_kind("db"):
            got = rec.data.get(fld)
            if part is not None:
                got = got.get(part) if isinstance(got, Mapping) else None
            if got == value:
                out.append(rec.name)
        return tuple(out)


def parse(text: str) -> Registry:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise OwnersError(f"не TOML: {e}") from None
    records: list[Record] = []
    state: list[StateKey] = []
    prefixes: list[Prefix] = []
    for kind, items in doc.items():
        if kind not in KINDS and kind not in RULES:
            raise OwnersError(f"неизвестный вид ресурса {kind!r}")
        if not isinstance(items, dict):
            raise OwnersError(f"[{kind}]: записи — таблицы `[{kind}.\"имя\"]`")
        if kind in RULES:
            keys, starts = _rules(kind, items)
            state += keys
            prefixes += starts
            continue
        for name, body in items.items():
            rec = _record(kind, name, body)
            records.append(rec)
            if kind == "state":
                state += _state_keys(f'[state."{name}"]', body, name, rec.owner)
    return Registry(tuple(records), tuple(state), tuple(prefixes))


@functools.lru_cache(maxsize=1)
def load() -> Registry:
    """Реестр поставки."""
    return parse(PATH.read_text(encoding="utf-8"))
