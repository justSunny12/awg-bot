"""owners.py — загрузчик реестра владения (`owners.toml`).

Один источник для сторожей, прав классов клиентов службы хоста, диспетчера агента и
операторов всей базы (снимок базы для копии, шов состояния, шаг схемы, сбор схемы ядра):
перечни таблиц и ключей они берут отсюда. Формат — шапка
самого `owners.toml`; он проверяется при загрузке целиком: неизвестный вид, лишнее поле, имя
владельца не по форме, значение не из перечня — `OwnersError` с местом.

Ключи состояния записаны видом `state`: таблица владельца и формы её ключей. Форма — имя ключа;
`N` в ней — номер (цифры), `*` в конце — любой хвост. Форма одна на таблицу: у разных таблиц
короткие имена ключей могут совпадать (`seen` у нескольких модулей шлюза) — ключ ищется в своей
таблице (`find_state(key, table=…)`); без таблицы ключ, записанный у нескольких, — `OwnersError`.
Поле `backup` — строкой на все ключи записи или таблицей «форма = значение» с умолчанием `"*"`;
уточнение стоит только у точного имени (у `rollback` — и у формы с маской: SQL по нему не строится). Поля `data` и `secret` — перечни точных форм ключей записи; `data` у
записи `state` обязательно (`[]` — ключей-данных нет): без него ключ-данные молча записывался бы «счётчиками».
"""
from __future__ import annotations

import fnmatch
import functools
import tomllib
from pathlib import Path
from typing import Final, Mapping

from awgbot.proto.owners_records import (_CLASS, _FORM, _MODULE, _OP, _PREFIX, _ST_TABLE,
                                         EXTERNAL, KINDS, NO_CLASSES, PARTS, PREFIX_FIELDS, RULES, STATE_FIELDS,
                                         OwnersError, Prefix, Record, StateKey, names)

PATH: Final[Path] = Path(__file__).with_name("owners.toml")
SLOT: Final = "slot"                                        # правило копии ключа по судьбе слота его номера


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
        raise OwnersError(f"{where}: owner — модуль с частью впереди (agent.backups), installer, upgrade42, "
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
    backup = body.get("backup")
    if backup is not None and not isinstance(backup, (str, dict)):
        raise OwnersError(f"{where}.backup: строка или таблица")
    if kind == "db" and (backup if backup is not None else "in") not in ("in", "out"):
        raise OwnersError(f"{where}.backup: in | out")
    if kind == "state" and _ST_TABLE.fullmatch(name) is None:
        raise OwnersError(f"{where}: имя — таблица состояния (st_<модуль>)")
    return Record(kind, name, owner, reads, clients, backup, writes)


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
        # `rollback` условий SQL не строит (ключ судится формой): уточнение и у формы с маской
        if fld != "rollback" and form != "*" and isinstance(form, str) and ("N" in form or form.endswith("*")):
            raise OwnersError(f"{where}.{fld}: уточнение стоит у точного имени, {form!r} — форма с маской")
    return out


def _state_keys(where: str, body: Mapping[str, object], table: str, owner: str) -> list[StateKey]:
    """Формы записи `state` или перечня снятых (у них владельца и таблицы нет)."""
    value = body.get("keys")
    if not isinstance(value, list) or not value:
        raise OwnersError(f"{where}.keys: нужен непустой список форм ключей")
    forms = names(value, f"{where}.keys", _FORM)
    cols = {fld: _by_form(body, fld, forms, where) for fld in STATE_FIELDS}
    if table and "data" not in body:
        raise OwnersError(f"{where}.data: поле обязательно — перечень ключей-данных или []")
    # правило по судьбе слота читает номер слота из ключа: у формы без `N` номера нет
    unnumbered = [f for f in forms if cols["backup"][f] == SLOT and "N" not in f]
    if unnumbered:
        raise OwnersError(f"{where}.backup: {SLOT} — только у форм с N, а {unnumbered[0]!r} без номера")
    marked = {fld: names(body.get(fld, []), f"{where}.{fld}", _FORM) for fld in ("data", "secret")}
    for fld, listed in marked.items():
        stray = [s for s in listed if s not in forms]
        if stray:
            raise OwnersError(f"{where}.{fld}: ключа {stray[0]!r} нет в keys")
    return [StateKey(f, table, owner, cols["backup"][f], data=f in marked["data"], retired=not owner,
                     secret=f in marked["secret"], rollback=cols["rollback"][f]) for f in forms]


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
        prefixes.append(Prefix(name, str(body.get("backup", ""))))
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

    def state_forms(self, *, backup: str | None = None, data: bool | None = None, table: str | None = None,
                    retired: bool | None = None, secret: bool | None = None) -> tuple[str, ...]:
        """Формы ключей состояния по полям, по порядку записи; без условий — все, со снятыми."""
        return tuple(k.form for k in self.state
                     if (backup is None or k.backup == backup) and (data is None or k.data == data)
                     and (table is None or k.table == table)
                     and (retired is None or k.retired == retired) and (secret is None or k.secret == secret))

    def state_prefixes(self, *, backup: str | None = None) -> tuple[str, ...]:
        """Начала ключей состояния с правилом на семейство, по порядку записи."""
        return tuple(p.name for p in self.prefixes if backup is None or p.backup == backup)

    def db(self, table: str) -> Record | None:
        """Запись таблицы базы."""
        return self._index.get(("db", table))

    def tables(self, *, backup: str) -> tuple[str, ...]:
        """Таблицы базы с полем `backup`, равным названному, по порядку записи."""
        return tuple(rec.name for rec in self.of_kind("db") if rec.backup == backup)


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


__all__ = ["KINDS", "OwnersError", "PATH", "PARTS", "Prefix", "Record", "Registry", "StateKey", "load", "parse"]
