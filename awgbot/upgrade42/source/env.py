"""env.py — файлы «ИМЯ=значение» 4.2.0: окружение установки `/etc/awg-bot/env`, `awg.state`, `firewall.env`.

Файл разбирается, а не исполняется: `$ИМЯ` и `$(…)` — просто знаки. Принимается то, что systemd, оболочка и бот 4.2.0
читают одинаково: значение без кавычек либо целиком в одной паре. Что они прочли бы по-разному (обратная черта, кавычка
внутри, имя дважды с разными значениями), — «испорчено»: гадать, с каким токеном работал бот, программа не берётся.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from ..errors import SourceError
from .files import Tree

ENV: Final = "/etc/awg-bot/env"
_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ODD: Final = re.compile(r"[\\\"'\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class Env:
    """Прочитанный файл. Значения — секреты по умолчанию: в `repr` их нет.

    `broken` — имена, чьё значение читается неоднозначно; `odd` — номера строк, которые не «ИМЯ=значение»: самих строк
    здесь нет, в них может лежать что угодно."""
    values: dict[str, str] = field(repr=False)
    broken: frozenset[str] = frozenset()
    odd: tuple[int, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self.values.keys() | self.broken))

    def get(self, name: str) -> str | None:
        """Значение; `None` — имени нет или оно испорчено, пустая строка — задано пустым."""
        return self.values.get(name)

    def sure(self, path: str, name: str) -> str | None:
        """То же, но испорченное значение — отказ: «имени нет» и «не понять» здесь значат разное."""
        if name in self.broken:
            raise SourceError(path, "unreadable", name) from None
        return self.get(name)


def _value(raw: str) -> str | None:
    """Значение строки; `None` — читается неоднозначно."""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return None if _ODD.search(value) else value


def parse(text: str) -> Env:
    values: dict[str, str] = {}
    broken: set[str] = set()
    odd: list[int] = []
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        name, eq, rest = line.partition("=")
        name = name.rstrip()
        if not eq or not _NAME.fullmatch(name):
            odd.append(n)
            continue
        value = _value(rest)
        if value is None or values.setdefault(name, value) != value:
            broken.add(name)
    return Env({k: v for k, v in values.items() if k not in broken}, frozenset(broken), tuple(odd))


def read(tree: Tree, path: str = ENV) -> Env | None:
    """Файл целиком; `None` — файла нет."""
    text = tree.text(path)
    return None if text is None else parse(text)
