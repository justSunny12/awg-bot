"""owners.py — загрузчик реестра владения (`owners.toml`).

Один источник для сторожей, прав классов клиентов core и диспетчера агента.
Формат проверяется при загрузке целиком: неизвестный вид, лишнее поле, имя
владельца не по форме — `OwnersError` с местом.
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
    "db": frozenset({"owner", "reads", "jrn", "backup", "replica"}),
    "file": frozenset({"owner", "reads"}),
    "unit": frozenset({"owner", "reads"}),
    "nft": frozenset({"owner", "reads"}),
    "netns": frozenset({"owner", "reads"}),
    "iface": frozenset({"owner", "reads", "grant"}),
    "conf": frozenset({"owner", "reads"}),
    "sock": frozenset({"owner", "reads"}),
    "job": frozenset({"owner"}),
    "op": frozenset({"owner", "clients"}),
    "tool": frozenset({"part"}),
}
# класса «сервер по каналу» нет: сервер для шлюза не клиент API, канал конфигурации — не транспорт
NO_CLASSES: Final = frozenset({"server", "link"})
_MODULE = re.compile(r"(core|agent|bot)(\.[a-z][a-z0-9_]*){0,4}")
_CLASS = re.compile(r"[a-z][a-z0-9_]{0,15}")
_OP = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}")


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
    data: Mapping[str, Any] = field(default_factory=dict)   # db: jrn, backup, replica — как записаны

    @property
    def part(self) -> str:
        return self.owner.split(".", 1)[0]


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
    return Record(kind, name, owner, reads, clients, grants, data)


class Registry:
    def __init__(self, records: tuple[Record, ...]) -> None:
        self.records: Final = records
        self._index: Final = {(r.kind, r.name): r for r in records}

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


def parse(text: str) -> Registry:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise OwnersError(f"не TOML: {e}") from None
    records: list[Record] = []
    for kind, items in doc.items():
        if kind not in KINDS:
            raise OwnersError(f"неизвестный вид ресурса {kind!r}")
        if not isinstance(items, dict):
            raise OwnersError(f"[{kind}]: записи — таблицы `[{kind}.\"имя\"]`")
        records.extend(_record(kind, name, body) for name, body in items.items())
    return Registry(tuple(records))


@functools.lru_cache(maxsize=1)
def load() -> Registry:
    """Реестр поставки."""
    return parse(PATH.read_text(encoding="utf-8"))
