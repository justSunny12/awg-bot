"""Сторож «наследование — только типы данных и исключения» в частях agent, core, bot.

Поведение частей собирается композицией: зависимости приходят аргументами
конструктора. Наследник чужого класса получает его внутренности мимо договора,
а правка предка молча меняет всех наследников.

Наследовать можно:
- исключения (встроенные и свои, чьи предки — исключения);
- типы данных: `Enum` и родня, `NamedTuple`, `TypedDict`, `Protocol`,
  `Generic[...]`, запись (`dataclass`) и её наследники.
Свой и импортированный из `awgbot` предок судится по определению, а не по
названию. Метакласс — тоже попадание.

Наследие — два закрытых перечня (файл → предки):
- `LEGACY` — каркас интерфейса Telegram, где наследования требует библиотека;
- `OUTSIDE_EXCEPTIONS` — исключения, чей предок — исключение вне `awgbot` и вне
  встроенных: по определению сторож его не узнаёт, а исключением он остаётся.
Все закрыты в обе стороны: новый файл или новый предок — провал; файл, где
предка больше нет (в том числе удалённый), — тоже провал.
"""
from __future__ import annotations

import ast
import functools
import importlib
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, inherit_bases, inherit_problems, parsed

PARTS = ("agent", "core", "bot")

# файл → предки, которых требует библиотека интерфейса
LEGACY: dict[str, frozenset[str]] = {
    # данные кнопок: разбор и упаковку строки по префиксу и полям даёт только предок библиотеки
    "awgbot/bot/callbacks.py": frozenset({"CallbackData"}),
    # вход и фильтр маршрутов: диспетчер зовёт только наследников своих предков
    "awgbot/bot/filters.py": frozenset({"BaseFilter"}),
    # учёт сообщений по ответам Telegram: посредник запросов сессия зовёт только у наследника своего предка
    "awgbot/bot/lists/msgs/watch.py": frozenset({"BaseRequestMiddleware"}),
    "awgbot/bot/middleware.py": frozenset({"BaseMiddleware"}),
    # группы состояний диалогов: имена «Группа:поле» для памяти диалогов собирает метакласс предка
    "awgbot/bot/states.py": frozenset({"StatesGroup"}),
    # отметка жизни по ответу на опрос: посредник запросов сессия зовёт только у наследника своего предка
    "awgbot/bot/tg/alive.py": frozenset({"BaseRequestMiddleware"}),
    # сессия Bot API с повтором; предел соединения — у коннектора: aiogram строит коннектор сессии только по
    # своему типу (`_connector_type`), а запросный таймаут, который он собирает сам, предел соединения не несёт
    "awgbot/bot/tg/session.py": frozenset({"AiohttpSession", "aiohttp.TCPConnector"}),
}

# файл → предки-исключения вне `awgbot` и вне встроенных: определения предка в дереве нет,
# поэтому сторож видит лишь имя и не судит его по определению
OUTSIDE_EXCEPTIONS: dict[str, frozenset[str]] = {}


def _files() -> list[Path]:
    return sorted(p for part in PARTS for p in (PKG / part).rglob("*.py") if "__pycache__" not in p.parts)


@functools.cache
def _scan() -> dict[str, frozenset[str]]:
    """Предки не по правилу по файлам — один обход на процесс прогона (спрашивают две проверки, ответ только читают).
    Пустой обход — провал здесь."""
    out: dict[str, frozenset[str]] = {}
    files = _files()
    assert files, "обход не видит ни одного файла — сторож смотрит не туда"
    for path in files:
        hits = inherit_problems(path)
        if hits:
            out[path.relative_to(ROOT).as_posix()] = inherit_bases(hits)
    return out


def _allowed() -> dict[str, frozenset[str]]:
    lists = (LEGACY, OUTSIDE_EXCEPTIONS)
    return {f: frozenset().union(*(one.get(f, frozenset()) for one in lists))
            for f in sorted(set().union(*lists))}


def problems(found: dict[str, frozenset[str]], legacy: dict[str, frozenset[str]]) -> list[str]:
    return [f"{f}: {', '.join(sorted(bases - legacy.get(f, frozenset())))}"
            for f, bases in sorted(found.items()) if bases - legacy.get(f, frozenset())]


def stale(found: dict[str, frozenset[str]], legacy: dict[str, frozenset[str]]) -> list[str]:
    return [f"{f}: {', '.join(sorted(bases - found.get(f, frozenset())))}"
            for f, bases in sorted(legacy.items()) if bases - found.get(f, frozenset())]


def resolved(rel: str, base: str) -> object:
    """Предок, как его видит файл: `модуль.Имя` — от импортированного модуля, `Имя` — по `from M import Имя`."""
    tree = parsed((ROOT / rel).read_text(encoding="utf-8"))
    head, _, name = base.rpartition(".")
    if not head:
        head = next(n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and not n.level and n.module
                    and any((a.asname or a.name) == name for a in n.names))
    return getattr(importlib.import_module(head), name)


def test_the_tree_is_clean_against_the_lists():
    bad = problems(_scan(), _allowed())
    assert not bad, ("наследование поведения в частях — собери композицией (зависимость аргументом "
                     "конструктора):\n" + "\n".join(bad))


def test_the_lists_are_closed_both_ways():
    old = stale(_scan(), _allowed())
    assert not old, "предка в файле больше нет — сними из перечня:\n" + "\n".join(old)
    assert list(LEGACY) == sorted(LEGACY) and all(LEGACY.values())
    assert list(OUTSIDE_EXCEPTIONS) == sorted(OUTSIDE_EXCEPTIONS) and all(OUTSIDE_EXCEPTIONS.values())
    assert not set(LEGACY) & set(OUTSIDE_EXCEPTIONS), "файл в двух перечнях"


def test_an_outside_exception_is_an_exception_from_outside():
    """Строка второго перечня держится только причиной: предок — исключение, и определён он не в `awgbot`.
    Циклом, а не параметрами: пустой перечень — зелёный прогон, а не пропуск."""
    for rel, bases in sorted(OUTSIDE_EXCEPTIONS.items()):
        for base in sorted(bases):
            cls = resolved(rel, base)
            assert isinstance(cls, type) and issubclass(cls, BaseException), f"{rel}: {base} — не исключение"
            assert not cls.__module__.startswith("awgbot"), f"{rel}: {base} определён в awgbot — его судит сторож"


def test_the_list_guards_catch_newcomers_new_bases_and_stale_lines():
    legacy = {"awgbot/bot/filters.py": frozenset({"BaseFilter"})}
    found = {"awgbot/bot/filters.py": frozenset({"BaseFilter"})}
    assert problems(found, legacy) == [] and stale(found, legacy) == []
    assert problems({**found, "awgbot/agent/zz.py": frozenset({"Plain"})}, legacy)
    assert problems({"awgbot/bot/filters.py": frozenset({"BaseFilter", "Plain"})}, legacy)
    assert stale({}, legacy)
    assert stale(found, {"awgbot/bot/filters.py": frozenset({"BaseFilter", "Filter"})})
    src = "from aiogram.zz import ZzBase\nclass A(ZzBase):\n    pass\n"
    found = {"awgbot/bot/zz/stray.py": inherit_bases(inherit_problems(PKG / "bot" / "zz" / "stray.py", src))}
    assert problems(found, legacy) == ["awgbot/bot/zz/stray.py: ZzBase"]


def test_the_scan_has_classes_to_judge_in_every_part():
    """Сторож не зелёный по пустоте: в каждой части есть наследники, и
    разрешённые он пропускает по определению, а не потому что не видит."""
    # Бот до первых модулей — пакет с одним описанием (`__init__.py`); сторож следит за ним с первого
    # файла, а «не зелёный по пустоте» требуется от частей, где модули уже есть.
    assert (PKG / "agent").is_dir() and (PKG / "core").is_dir()
    for part in (p for p in PARTS if any(f.name != "__init__.py" for f in (PKG / p).rglob("*.py"))):
        heirs = [p for p in (PKG / part).rglob("*.py")
                 if any(isinstance(n, ast.ClassDef) and n.bases for n in ast.walk(parsed(p.read_text(encoding="utf-8"))))]
        assert heirs, f"в части {part} нет ни одного наследника — сторожу нечего проверять"
    errors = PKG / "agent" / "kernel" / "errors.py"
    assert inherit_problems(errors) == []
    assert inherit_problems(errors, errors.read_text(encoding="utf-8") + "\nclass Zz(dict):\n    pass\n")


_HEAD = '''
from __future__ import annotations
import enum
from dataclasses import dataclass
from enum import StrEnum
from typing import Generic, NamedTuple, Protocol, TypedDict, TypeVar
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import KernelError
T = TypeVar("T")
class Plain:
    pass
@dataclass(frozen=True)
class Record:
    x: int
class Refused(Exception):
    pass
'''


@pytest.mark.parametrize("line", [
    "class A(Exception): pass",
    "class A(ValueError): pass",
    "class A(Refused): pass",
    "class A(Refused, LookupError): pass",
    "class A(ApiError): pass",
    "class A(KernelError): pass",
    "class A(StrEnum): X = 'x'",
    "class A(enum.IntFlag): X = 1",
    "class A(NamedTuple): x: int",
    "class A(TypedDict): x: int",
    "class A(Protocol): pass",
    "class A(Protocol[T]): pass",
    "class A(Generic[T]): pass",
    "class A(Record): pass",
    "@dataclass\nclass A(Record):\n    y: int = 0",
    "class A(Page[int]): pass",
    "class A: pass",
    "class A(Refused):\n    class Inner(Exception): pass",
])
def test_data_types_and_exceptions_may_be_inherited(line):
    assert inherit_problems(PKG / "agent" / "zz.py", _HEAD + line + "\n") == [], line


@pytest.mark.parametrize("line, base", [
    ("class A(Plain): pass", "Plain"),
    ("class A(Kernel): pass", "Kernel"),
    ("class A(Record, Plain): pass", "Plain"),
    ("class A(dict): pass", "dict"),
    ("class A(object): pass", "object"),
    ("import threading\nclass A(threading.Thread): pass", "threading.Thread"),
    ("from aiogram.filters import BaseFilter\nclass A(BaseFilter): pass", "BaseFilter"),
    ("class Error: pass\nclass A(Error): pass", "Error"),
    ("class StrEnum: pass\nclass A(StrEnum): pass", "StrEnum"),
    ("from awgbot.agent.kernel.db import Kernel as ValueError\nclass A(ValueError): pass", "ValueError"),
    ("class B(Plain): pass\nclass A(B): pass", "B"),
    ("class A(make()): pass", "make()"),
    ("def f():\n    class A(Plain): pass", "Plain"),
    ("import abc\nclass A(metaclass=abc.ABCMeta): pass", "metaclass=abc.ABCMeta"),
    ("import sqlite3\nclass A(sqlite3.IntegrityError): pass", "sqlite3.IntegrityError"),
])
def test_behaviour_is_not_inherited(line, base):
    hits = inherit_problems(PKG / "agent" / "zz.py", _HEAD + line + "\n")
    assert base in inherit_bases(hits), (line, hits)
