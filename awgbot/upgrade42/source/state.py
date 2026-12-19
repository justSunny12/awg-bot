"""state.py — состояние 4.2.0 (`server_state`): ключи, разобранные по форме имени.

Пустое значение — «ключа нет»: так 4.2.0 снимает свои ключи. Такой ключ отбрасывается до разбора имени и остаётся
только счётом.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from ..catalog.state import Form, parse
from ..errors import SourceError
from .db import Base


@dataclass(frozen=True, slots=True)
class Key:
    """Непустой ключ знакомой формы. Значение — секрет по умолчанию: в `repr` его нет."""
    name: str
    form: Form
    params: dict[str, str]
    value: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class State:
    """Состояние целиком: знакомые ключи, имена незнакомых и число пустых."""
    keys: tuple[Key, ...]
    unknown: tuple[str, ...]
    empty: int

    def of(self, form: str) -> Iterator[Key]:
        """Ключи одной формы, в порядке имён."""
        return (k for k in self.keys if k.form.name == form)


def read(base: Base) -> State:
    keys: list[Key] = []
    unknown: list[str] = []
    empty = 0
    for row in base.rows("server_state", ("key", "value")):
        name, value = row["key"], row["value"]
        if not isinstance(name, str) or not isinstance(value, str):
            raise SourceError("server_state", "unreadable", "type")
        if not value:
            empty += 1
        elif (named := parse(name)) is None:
            unknown.append(name)
        else:
            keys.append(Key(name, named.form, named.params, value))
    return State(tuple(sorted(keys, key=lambda k: k.name)), tuple(sorted(unknown)), empty)
