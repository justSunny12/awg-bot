"""owners.py — загрузчик реестра владения (`owners.toml`).

Один источник для сторожей, прав классов клиентов службы хоста, диспетчера агента и
операторов всей базы (журнал резерва, реплика пакета, слияние копий, шаг схемы, сбор схемы
ядра): перечни таблиц, ключей, ссылок и правил колонок они берут отсюда. Формат — шапка
самого `owners.toml`; он проверяется при загрузке целиком: неизвестный вид, лишнее поле, имя
владельца не по форме, значение не из перечня — `OwnersError` с местом.

Ключи состояния записаны видом `state`: таблица владельца и формы её ключей. Форма — имя ключа;
`N` в ней — номер (цифры), `*` в конце — любой хвост. Форма одна на таблицу: у разных таблиц
короткие имена ключей могут совпадать (`seen` у нескольких модулей шлюза) — ключ ищется в своей
таблице (`find_state(key, table=…)`); без таблицы ключ, записанный у нескольких, — `OwnersError`.
Поля `jrn`, `backup`, `replica` — строкой на все ключи записи или таблицей «форма = значение» с
умолчанием `"*"`; уточнение стоит только у точного имени: по нему пишутся условия SQL.

Поле `rows` таблицы базы — какие её строки общие для пары серверов: «колонка = [значения]». Из
него строят условие строки и SQL (триггеры журнала, очистка реплики) — поэтому имя колонки и
значения проверяются по форме здесь: в текст запроса они идут литералами.
"""
from __future__ import annotations

import fnmatch
import functools
import tomllib
from pathlib import Path
from typing import Final, Mapping

from awgbot.proto.owners_records import (_CLASS, _COLUMN, _FORM, _MODULE, _OP, _PREFIX, _ROW_VALUE, _ST_TABLE,
                                         EXTERNAL, JRN, KINDS, NO_CLASSES, PARTS, PREFIX_FIELDS, RULES, STATE_FIELDS,
                                         DbFacts, OwnersError, Prefix, Record, Ref, StateKey, db_facts, names)

PATH: Final[Path] = Path(__file__).with_name("owners.toml")


def _record(kind: str, name: str, body: object) -> Record:
    where = f'[{kind}."{name}"]'
    if not isinstance(body, dict):
        raise OwnersError(f"{where}: запись — таблица")
    extra = set(body) - KINDS[kind]
    if extra:
        raise OwnersError(f"{where}: лишнее поле {sorted(extra)[0]!r}")
    if not name or name != name.strip():
        raise OwnersError(f"{where}: пустое имя ресурса")
    reads = names(body.get("reads", []), f"{where}.reads", _MODULE)
    if kind == "tool":
        part = body.get("part")
        if part not in PARTS:
            raise OwnersError(f"{where}: part — одна из {', '.join(PARTS)}")
        return Record(kind, name, str(part), reads)
    owner = body.get("owner")
    if not isinstance(owner, str) or _MODULE.fullmatch(owner) is None:
        raise OwnersError(f"{where}: owner — модуль с частью впереди (agent.reserve), installer, upgrade42, "
                          "tool.<имя> или external")
    if owner in reads:
        raise OwnersError(f"{where}.reads: владелец читает и так")
    writes = names(body.get("writes", []), f"{where}.writes", _MODULE)
    if owner == EXTERNAL and kind != "unit":
        raise OwnersError(f"{where}: владелец {EXTERNAL} — только у юнита системы")
    if EXTERNAL in reads or EXTERNAL in writes:
        raise OwnersError(f"{where}: {EXTERNAL} — владелец юнита системы, а не читатель или писатель")
    clients = frozenset(names(body.get("clients", []), f"{where}.clients", _CLASS))
    if clients & NO_CLASSES:
        raise OwnersError(f"{where}.clients: класса {sorted(clients & NO_CLASSES)[0]!r} не бывает")
    if kind == "op" and (not clients or _OP.fullmatch(name) is None):
        raise OwnersError(f"{where}: операции нужны имя «модуль.метод» и clients")
    data = {key: body[key] for key in ("jrn", "backup", "replica") if key in body}
    for key, value in data.items():
        if not isinstance(value, (str, dict)):
            raise OwnersError(f"{where}.{key}: строка или таблица")
    facts = DbFacts()
    if kind == "db":
        _db_fields(where, data)
        facts = db_facts(where, body)
    if kind == "state" and _ST_TABLE.fullmatch(name) is None:
        raise OwnersError(f"{where}: имя — таблица состояния (st_reserve)")
    return Record(kind, name, owner, reads, clients, data, _rows(body.get("rows", {}), where), writes, facts)


def _db_fields(where: str, data: Mapping[str, object]) -> None:
    """Поля журнала, копии и реплики таблицы базы — значения из перечней шапки."""
    jrn = data.get("jrn")
    if jrn is not None and any(cls not in JRN for cls in (jrn.values() if isinstance(jrn, dict) else (jrn,))):
        raise OwnersError(f"{where}.jrn: класс — один из {', '.join(JRN)}")
    backup = data.get("backup")
    if backup is not None and backup not in ("in", "out"):
        raise OwnersError(f"{where}.backup: in | out")
    replica = data.get("replica")
    if replica is not None:
        allowed = {"pkg": ("in", "out", "keys"), "merge": ("rows", "cur", "rep", "append", "keys")}
        if not isinstance(replica, dict) or set(replica) - set(allowed) or any(
                replica[k] not in allowed[k] for k in replica):
            raise OwnersError(f"{where}.replica: {{ pkg = in | out | keys, merge = rows | cur | rep | append | keys }}")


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
        out[column] = names(values, f"{where}.rows.{column}", _ROW_VALUE)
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
    # значение на всю запись (строкой или «*») действует и на формы с маской: таблица записи — своя;
    # уточнение одной формы — только у точного имени (по нему пишутся условия SQL)
    for form in spec:
        if form != "*" and isinstance(form, str) and ("N" in form or form.endswith("*")):
            raise OwnersError(f"{where}.{fld}: уточнение стоит у точного имени, {form!r} — форма с маской")
    return out


def _state_keys(where: str, body: Mapping[str, object], table: str, owner: str) -> list[StateKey]:
    """Формы записи `state` или перечня снятых (у них владельца и таблицы нет)."""
    value = body.get("keys")
    if not isinstance(value, list) or not value:
        raise OwnersError(f"{where}.keys: нужен непустой список форм ключей")
    forms = names(value, f"{where}.keys", _FORM)
    cols = {fld: _by_form(body, fld, forms, where) for fld in STATE_FIELDS}
    secret = names(body.get("secret", []), f"{where}.secret", _FORM)
    stray = [s for s in secret if s not in forms]
    if stray:
        raise OwnersError(f"{where}.secret: ключа {stray[0]!r} нет в keys")
    return [StateKey(f, table, owner, cols["jrn"][f], cols["backup"][f], cols["replica"][f], retired=not owner,
                     secret=f in secret) for f in forms]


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
        self._exact: Final[dict[str, list[StateKey]]] = {}
        for k in state:
            if k.exact:
                self._exact.setdefault(k.form, []).append(k)
        self._masks: Final = tuple((k.pattern(), k) for k in state if not k.exact)
        seen: set[tuple[str, str]] = set()
        for key in state:
            if (key.table, key.form) in seen:
                raise OwnersError(f"форма ключа состояния {key.form!r} записана дважды в {key.table or 'снятых'}")
            seen.add((key.table, key.form))
        live = [k for k in state if not k.retired]
        for gone in (k for k in state if k.retired):
            # снятый ключ не бывает и живым ни в одной таблице: его значения читают только по снятым
            clash = [k for k in live if k.pattern().fullmatch(gone.sample()) or gone.pattern().fullmatch(k.sample())]
            if clash:
                raise OwnersError(f"ключ состояния {gone.form!r} записан снятым, а форма {clash[0].form!r} "
                                  f"живая в {clash[0].table} — у ключа один владелец")
        for key in state:
            if self.find_state(key.sample(), table=key.table) is not key:
                raise OwnersError(f"форма ключа состояния {key.form!r} пересекается с другой в {key.table}")
            barred = [p.name for p in prefixes if p.replica == "never" and key.sample().startswith(p.name)]
            if barred and key.replica == "in":
                raise OwnersError(f"ключ состояния {key.form!r} едет в реплику, а начало {barred[0]!r} не едет никогда")
        for rec in self.of_kind("db"):
            self._db_links(rec)

    def _db_links(self, rec: Record) -> None:
        """Ссылки и ребёнок записи `db` называют таблицы реестра."""
        where = f'[db."{rec.name}"]'
        for ref in rec.facts.refs:
            if ("db", ref.table) not in self._index:
                raise OwnersError(f"{where}.refs.{ref.column}: таблицы {ref.table!r} нет в реестре")
        if rec.facts.sole_child and ("db", rec.facts.sole_child) not in self._index:
            raise OwnersError(f"{where}.sole_child: таблицы {rec.facts.sole_child!r} нет в реестре")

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
        """Вправе ли модуль называть ресурс: владелец, его подмодуль, названный в `reads` или `writes`."""
        rec = self.find(kind, name)
        if rec is None:
            return False
        return any(module == m or module.startswith(m + ".") for m in (rec.owner, *rec.reads, *rec.writes))

    def op_clients(self, module: str) -> dict[str, frozenset[str]]:
        """Классы клиентов операций модуля — для `Dispatcher.add(module, …, clients=…)`."""
        return {r.name: r.clients for r in self.of_kind("op") if r.name.rpartition(".")[0] == module}

    def find_state(self, key: str, *, table: str | None = None) -> StateKey | None:
        """Запись настоящего ключа состояния: точное имя, иначе единственная подходящая форма; `table` —
        только в этой таблице (снятые — `""`). Без таблицы ключ, записанный в нескольких, — `OwnersError`."""
        exact = [k for k in self._exact.get(key, ()) if table is None or k.table == table]
        found = exact or [k for pattern, k in self._masks
                          if (table is None or k.table == table) and pattern.fullmatch(key)]
        if len(found) > 1:
            raise OwnersError(
                f"ключ состояния {key!r}: подходят формы {sorted(f'{k.table}:{k.form}' for k in found)} — "
                "назови таблицу")
        return found[0] if found else None

    def state_forms(self, *, jrn: str | None = None, backup: str | None = None, replica: str | None = None,
                    table: str | None = None, retired: bool | None = None,
                    secret: bool | None = None) -> tuple[str, ...]:
        """Формы ключей состояния по полям, по порядку записи; без условий — все, со снятыми."""
        return tuple(k.form for k in self.state
                     if (jrn is None or k.jrn == jrn) and (backup is None or k.backup == backup)
                     and (replica is None or k.replica == replica) and (table is None or k.table == table)
                     and (retired is None or k.retired == retired) and (secret is None or k.secret == secret))

    def state_prefixes(self, *, backup: str | None = None, replica: str | None = None) -> tuple[str, ...]:
        """Начала ключей состояния с правилом на семейство, по порядку записи."""
        return tuple(p.name for p in self.prefixes
                     if (backup is None or p.backup == backup) and (replica is None or p.replica == replica))

    def rows(self, table: str) -> Mapping[str, tuple[str, ...]]:
        """Условие общих строк таблицы базы: колонка → значения; пусто — общие все строки."""
        rec = self._index.get(("db", table))
        return rec.rows if rec is not None else {}

    def db(self, table: str) -> Record | None:
        """Запись таблицы базы."""
        return self._index.get(("db", table))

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


__all__ = ["DbFacts", "JRN", "KINDS", "OwnersError", "PATH", "PARTS", "Prefix", "Record", "Ref", "Registry", "StateKey",
           "load", "parse"]
