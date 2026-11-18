"""owners_records.py — формы записей реестра владения: виды, поля, перечни значений, разобранные записи.

Разбирает файл `owners.py`; здесь — что о записи знают её читатели (сторожа, служба хоста, операторы
всей базы, сбор схемы ядра) и разбор полей таблицы базы, которые описывают её строки (номер, ссылки,
уникальность, служебные колонки, данные хоста, история).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Final, Mapping

# часть инструмента `tools/` (`[tool.*].part`): часть поставки, к договорам которой он ходит
PARTS: Final = ("agent", "core", "bot")
# владелец юнита системы, которым продукт не владеет (читает или перезапускает): только у `unit`
EXTERNAL: Final = "external"
# вид ресурса → допустимые поля записи
KINDS: Final[dict[str, frozenset[str]]] = {
    "db": frozenset({"owner", "reads", "jrn", "backup", "replica", "rows", "id", "refs", "unique", "quiet", "hidden",
                     "sole_child", "trim", "tail", "counter", "history", "not_refs"}),
    "state": frozenset({"owner", "keys", "jrn", "backup", "replica", "secret"}),
    "conf": frozenset({"owner", "reads"}),
    "file": frozenset({"owner", "reads", "writes"}),
    "sock": frozenset({"owner", "reads"}),
    "unit": frozenset({"owner", "reads"}),
    "nft": frozenset({"owner", "reads"}),
    "iface": frozenset({"owner", "reads"}),
    "netns": frozenset({"owner", "reads"}),
    "user": frozenset({"owner", "reads"}),
    "op": frozenset({"owner", "clients"}),
    "tool": frozenset({"part", "reads"}),
}
# записи без владельца: начала ключей состояния с правилом на всё семейство и снятые ключи
RULES: Final[dict[str, frozenset[str]]] = {
    "stateprefix": frozenset({"backup", "replica"}),
    "retired": frozenset({"keys", "backup"}),
}
# классы данных журнала резерва — те же слова, что в классах журнала резерва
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
# владелец и читатель: модуль с частью впереди, скрипты поставки, инструмент, переходный пакет,
# ресурс системы (его пишет не поставка: sshd, nftables, dnsmasq)
_MODULE: Final = re.compile(r"agent(\.[a-z][a-z0-9_]*){1,4}|core(\.[a-z][a-z0-9_]*){0,4}|bot|installer|upgrade42"
                            r"|external|tool\.[a-z][a-z0-9_]*")
_CLASS: Final = re.compile(r"[a-z][a-z0-9_]{0,15}")
_OP: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}")
_ST_TABLE: Final = re.compile(r"st_[a-z][a-z0-9_]*")
_FORM: Final = re.compile(r"[a-z][a-z0-9_:N]*\*?")
_PREFIX: Final = re.compile(r"[a-z][a-z0-9_:]*")
_COLUMN: Final = re.compile(r"[a-z][a-z0-9_]*")
_ROW_VALUE: Final = re.compile(r"[a-z][a-z0-9_]*")
_TABLE: Final = re.compile(r"[a-z][a-z0-9_]*")
_COUNTER: Final = re.compile(r"agent(\.[a-z][a-z0-9_]*){1,4}")


class OwnersError(ValueError):
    """Реестр владения записан не по форме."""


@dataclass(frozen=True)
class Ref:
    """Колонка-ссылка: на номер таблицы-родителя; `when` — ссылка действует, когда колонка той же
    строки несёт это значение (`purpose = profile`); `None` — всегда."""
    column: str
    table: str
    when: tuple[str, str] | None = None


@dataclass(frozen=True)
class DbFacts:
    """Что записано о строках таблицы базы (поля `id`, `refs`, `unique`, `quiet`, `hidden`,
    `sole_child`, `trim`, `tail`, `counter`, `history`, `not_refs`; шапка `owners.toml`)."""
    id_column: str = ""                                     # своя колонка номера; пусто — своего номера нет
    id_order: int = 0                                       # порядок переноса: родитель — меньшим числом
    refs: tuple[Ref, ...] = ()
    unique: tuple[tuple[str, ...], ...] = ()
    quiet: tuple[str, ...] = ()
    hidden: tuple[str, ...] = ()
    sole_child: str = ""
    trim: Mapping[str, object] = field(default_factory=dict)
    tail: bool = True
    counter: str = ""
    history_at: str = ""                                    # колонка момента архивации; пусто — не история
    not_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Record:
    kind: str
    name: str
    owner: str                                              # у `tool` — часть
    reads: tuple[str, ...] = ()
    clients: frozenset[str] = frozenset()                   # op: классы клиентов
    data: Mapping[str, Any] = field(default_factory=dict)   # db, state: jrn, backup, replica — как записаны
    rows: Mapping[str, tuple[str, ...]] = field(default_factory=dict)     # db: колонка → значения общих строк
    writes: tuple[str, ...] = ()                            # file: кто ещё пишет (установщик, переходный пакет)
    facts: DbFacts = field(default_factory=DbFacts)         # db: строки таблицы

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
    secret: bool = False                                    # значение не идёт в журнал, отказы и отчёты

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


def names(value: object, where: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) and pattern.fullmatch(x) for x in value):
        raise OwnersError(f"{where}: нужен список имён")
    if len(set(value)) != len(value):
        raise OwnersError(f"{where}: повтор в списке")
    return tuple(value)


def _ref(where: str, column: str, spec: object) -> Ref:
    if isinstance(spec, str) and _TABLE.fullmatch(spec):
        return Ref(column, spec)
    if isinstance(spec, dict) and set(spec) == {"table", "when"} and isinstance(spec["table"], str) \
            and _TABLE.fullmatch(spec["table"]) and isinstance(spec["when"], dict) and len(spec["when"]) == 1:
        (col, value), = spec["when"].items()
        if _COLUMN.fullmatch(col) and isinstance(value, str) and _ROW_VALUE.fullmatch(value):
            return Ref(column, spec["table"], (col, value))
    raise OwnersError(f"{where}.refs.{column}: таблица-родитель или {{ table = …, when = {{ колонка = значение }} }}")


def db_facts(where: str, body: Mapping[str, Any]) -> DbFacts:
    """Поля строк таблицы базы; не по форме — `OwnersError` с местом."""
    id_spec = body.get("id", {})
    if not isinstance(id_spec, dict) or (id_spec and (
            set(id_spec) != {"column", "order"} or not isinstance(id_spec["column"], str)
            or _COLUMN.fullmatch(id_spec["column"]) is None or not isinstance(id_spec["order"], int)
            or isinstance(id_spec["order"], bool))):
        raise OwnersError(f"{where}.id: {{ column = …, order = N }}")
    refs: list[Ref] = []
    raw_refs = body.get("refs", {})
    if not isinstance(raw_refs, dict):
        raise OwnersError(f"{where}.refs: таблица «колонка = родитель»")
    for column, spec in raw_refs.items():
        if _COLUMN.fullmatch(column) is None:
            raise OwnersError(f"{where}.refs: имя колонки {column!r}")
        # колонка, ссылающаяся по условию на разных родителей, — перечнем ссылок с условиями
        specs = spec if isinstance(spec, list) and spec and all(isinstance(s, dict) for s in spec) else [spec]
        refs += [_ref(where, column, one) for one in specs]
    unique = body.get("unique", [])
    if not isinstance(unique, list):
        raise OwnersError(f"{where}.unique: перечень наборов колонок")
    sets = tuple(names(one, f"{where}.unique", _COLUMN) for one in unique)
    if any(not one for one in sets):
        raise OwnersError(f"{where}.unique: пустой набор колонок")
    trim = body.get("trim", {})
    if not isinstance(trim, dict) or any(_COLUMN.fullmatch(k) is None or isinstance(v, (dict, list))
                                         for k, v in trim.items()):
        raise OwnersError(f"{where}.trim: таблица «колонка = значение»")
    history = body.get("history", {})
    if not isinstance(history, dict) or (history and (set(history) != {"at"} or not isinstance(history["at"], str)
                                                      or _COLUMN.fullmatch(history["at"]) is None)):
        raise OwnersError(f"{where}.history: {{ at = колонка }}")
    tail = body.get("tail", True)
    sole = body.get("sole_child", "")
    counter = body.get("counter", "")
    if not isinstance(tail, bool):
        raise OwnersError(f"{where}.tail: true | false")
    if not isinstance(sole, str) or (sole and _TABLE.fullmatch(sole) is None):
        raise OwnersError(f"{where}.sole_child: имя таблицы")
    if not isinstance(counter, str) or (counter and _COUNTER.fullmatch(counter) is None):
        raise OwnersError(f"{where}.counter: модуль агента (agent.traffic)")
    return DbFacts(
        id_column=str(id_spec.get("column", "")), id_order=int(id_spec.get("order", 0)), refs=tuple(refs),
        unique=sets, quiet=names(body.get("quiet", []), f"{where}.quiet", _COLUMN),
        hidden=names(body.get("hidden", []), f"{where}.hidden", _COLUMN), sole_child=sole, trim=dict(trim),
        tail=tail, counter=counter, history_at=str(history.get("at", "")),
        not_refs=names(body.get("not_refs", []), f"{where}.not_refs", _COLUMN))


__all__ = ["DbFacts", "EXTERNAL", "JRN", "KINDS", "NO_CLASSES", "OwnersError", "PARTS", "PREFIX_FIELDS", "Prefix",
           "RULES", "Record", "Ref", "STATE_FIELDS", "StateKey", "db_facts", "names"]
