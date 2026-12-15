"""owners_records.py — формы записей реестра владения: виды, поля, перечни значений, разобранные записи.

Разбирает файл `owners.py`; здесь — что о записи знают её читатели (сторожа, служба хоста, операторы
всей базы, сбор схемы ядра). О строках таблиц базы реестр не говорит: ссылки — в DDL модулей, таблицы истории —
`HISTORIES` их схем.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final, Mapping

# часть инструмента `tools/` (`[tool.*].part`): часть поставки, к договорам которой он ходит
PARTS: Final = ("agent", "core", "bot")
# владелец юнита системы, которым продукт не владеет (читает или перезапускает): только у `unit`
EXTERNAL: Final = "external"
# вид ресурса → допустимые поля записи
KINDS: Final[dict[str, frozenset[str]]] = {
    "db": frozenset({"owner", "reads", "backup"}),
    "state": frozenset({"owner", "keys", "backup", "data", "secret", "rollback"}),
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
    "stateprefix": frozenset({"backup"}),
    "retired": frozenset({"keys", "backup"}),
}
# поле ключа состояния → значения; первое — когда поле не записано
STATE_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    # восстановление копии: по линии базы / из копии / сбросить / текущее на любой линии / фраза;
    # out — в копию ключ не идёт вовсе: снимок базы для копии его вырезает; slot — по судьбе слота N в
    # плане восстановления (только у форм с `N`)
    "backup": ("line", "copy", "reset", "current", "phrase", "out", "slot"),
    # возврат на прежнюю версию со снимком данных: snap — значение из снимка (как вся база); current — нынешнее
    # (связь сервера со шлюзами: ключ переносится в возвращённую базу, нет его сейчас — снимается и там)
    "rollback": ("snap", "current"),
}
PREFIX_FIELDS: Final[dict[str, tuple[str, ...]]] = {"backup": ("current", "out")}
# у службы хоста нет клиентов «сервер по каналу» и «линк»: её операции зовут только части своего хоста
# (класс `server` провода агента шлюза — другой провод, не этот реестр)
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


class OwnersError(ValueError):
    """Реестр владения записан не по форме."""


@dataclass(frozen=True)
class Record:
    kind: str
    name: str
    owner: str                                              # у `tool` — часть
    reads: tuple[str, ...] = ()
    clients: frozenset[str] = frozenset()                   # op: классы клиентов
    backup: str | Mapping[str, Any] | None = None           # db, state: поле `backup` как записано; нет — None
    writes: tuple[str, ...] = ()                            # file: кто ещё пишет (установщик, переходный пакет)

    @property
    def part(self) -> str:
        return self.owner.split(".", 1)[0]


@dataclass(frozen=True)
class StateKey:
    """Форма ключа состояния: чья и что с ней делают копия и шов состояния."""
    form: str
    table: str                                              # таблица владельца; у снятого — ""
    owner: str                                              # у снятого — ""
    backup: str
    data: bool = False                                      # запись — вид транзакции «данные», а не «счётчики»
    retired: bool = False                                   # писателя нет: ключ лежит только в старых базах
    secret: bool = False                                    # значение не идёт в журнал, отказы и отчёты
    rollback: str = "snap"                                  # при возврате на прежнюю версию: из снимка | нынешнее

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


def names(value: object, where: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) and pattern.fullmatch(x) for x in value):
        raise OwnersError(f"{where}: нужен список имён")
    if len(set(value)) != len(value):
        raise OwnersError(f"{where}: повтор в списке")
    return tuple(value)


__all__ = ["EXTERNAL", "KINDS", "NO_CLASSES", "OwnersError", "PARTS", "PREFIX_FIELDS", "Prefix", "RULES", "Record",
           "STATE_FIELDS", "StateKey", "names"]
