"""events_types.py — типы полей событий: закрытый перечень, проверка значения, образец.

Всё, что лежит в событии, можно показать любому из его адресатов, поэтому типа
для секрета нет и добавить его нельзя: перечень — константа. Ссылка на сущность
(профиль, устройство, шлюз, участник) несёт номер и имя на момент события: к
показу сущность могла исчезнуть или сменить имя.

`marked` — готовая размеченная строка: её собирает функция слов пакета `render` в
месте выпуска (строка перечня с именем и ссылкой-меткой, замечание старта). Это не
текст для человека «как есть» от модуля, а кусок разметки той же грамматики, что у
шаблона: теги и метки ссылок в нём понимает интерфейс, простая форма их снимает.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Final, Mapping

SCALARS: Final = ("int", "str", "bool", "bytes_count", "moment", "duration", "address", "reason_code", "version",
                  "server", "marked")
# ссылки на сущности: номер и имя на момент события (сущность к показу могла исчезнуть)
REFS: Final = ("participant", "profile", "device", "slot")
TYPES: Final = SCALARS + REFS
_REASON: Final = re.compile(r"[a-z0-9_]+")
_VERSION: Final = re.compile(r"[0-9]+(\.[0-9]+){1,3}")

_SAMPLES: Final[Mapping[str, object]] = {
    "int": 3,
    "str": "Проба",
    "bool": True,
    "bytes_count": 1_610_612_736,
    "moment": "2026-01-15T12:00:00+03:00",
    "duration": 5400,
    "address": "192.0.2.10",
    "reason_code": "unknown",
    "version": "5.0.0",
    "server": "Сервер 2",
    "marked": "Проба",
    "participant": {"id": 7, "name": "Проба"},
    "profile": {"id": 12, "name": "Проба"},
    "device": {"id": 40, "name": "Ноутбук"},
    "slot": {"id": 1, "name": "Шлюз"},
}


def optional(kind: str) -> bool:
    """Поле необязательное: тип записан с `?` — события без него бывают."""
    return kind.endswith("?")


def base_of(kind: str) -> str:
    """Тип без пометки необязательности."""
    return kind[:-1] if kind.endswith("?") else kind


def item_of(kind: str) -> str | None:
    """Тип элемента у `list<тип>`; у прочих — `None`."""
    kind = base_of(kind)
    if kind.startswith("list<") and kind.endswith(">"):
        return kind[5:-1]
    return None


def known_type(kind: str) -> bool:
    item = item_of(kind)
    return (item if item is not None else base_of(kind)) in TYPES


def sample_of(kind: str) -> object:
    """Значение-образец типа: постоянное, сериализуемое, проходит `fits`."""
    item = item_of(kind)
    if item is not None:
        return [_SAMPLES[item]]
    return _SAMPLES[base_of(kind)]


def _moment(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def fits(kind: str, value: object) -> bool:
    """Значение — этого типа (пометка необязательности на значение не влияет)."""
    kind = base_of(kind)
    item = item_of(kind)
    if item is not None:
        return isinstance(value, (list, tuple)) and all(fits(item, v) for v in value)
    if kind in REFS:
        return (isinstance(value, Mapping) and set(value) == {"id", "name"}
                and isinstance(value["id"], int) and not isinstance(value["id"], bool)
                and isinstance(value["name"], str))
    if kind == "bool":
        return isinstance(value, bool)
    if kind in ("int", "bytes_count", "duration"):
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        return kind == "int" or value >= 0
    if kind == "moment":
        return _moment(value)
    if not isinstance(value, str):
        return False
    if kind == "reason_code":
        return _REASON.fullmatch(value) is not None
    if kind == "version":
        return _VERSION.fullmatch(value) is not None
    if kind in ("address", "server"):
        return bool(value)
    return True                                                   # str
