"""Сторож «наследование — только типы данных и исключения» в частях agent, core, bot.

Поведение частей собирается композицией: зависимости приходят аргументами
конструктора. Наследник чужого класса получает его внутренности мимо договора,
а правка предка молча меняет всех наследников — так устроен прежний слой
(`Services` из двух десятков предков), и переезд от этого уходит.

Наследовать можно:
- исключения (встроенные и свои, чьи предки — исключения);
- типы данных: `Enum` и родня, `NamedTuple`, `TypedDict`, `Protocol`,
  `Generic[...]`, запись (`dataclass`) и её наследники.
Свой и импортированный из `awgbot` предок судится по определению, а не по
названию. Метакласс — тоже попадание.

Наследие — закрытый перечень `LEGACY` (файл → предки): каркас интерфейса
Telegram, где наследования требует библиотека. Закрыт в обе стороны: новый
файл или новый предок — провал; файл, где предка больше нет, — тоже провал.
В перечне только модули, бывшие на начало переезда, и файлы, куда такой модуль
перенесён целиком (закрытая карта `MOVED`): перенос не делает наследие новым, но
и не открывает дверь — файл вне карты, чужой предок или копия на прежнем месте
проваливаются.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, data_lines, inherit_bases, inherit_problems, module_name, start_modules

pytestmark = pytest.mark.unit

PARTS = ("agent", "core", "bot")

# файл → предки, которых требует библиотека интерфейса
LEGACY: dict[str, frozenset[str]] = {
    "awgbot/bot/callbacks.py": frozenset({"CallbackData"}),
    "awgbot/bot/filters.py": frozenset({"BaseFilter"}),
    "awgbot/bot/lists/msgs/watch.py": frozenset({"BaseRequestMiddleware"}),
    "awgbot/bot/middleware.py": frozenset({"BaseMiddleware"}),
    "awgbot/bot/roles.py": frozenset({"RoleCB"}),
    "awgbot/bot/sections/__init__.py": frozenset({"Filter"}),
    "awgbot/bot/states.py": frozenset({"StatesGroup"}),
    "awgbot/bot/tg/session.py": frozenset({"AiohttpSession"}),
}

# новый файл ← модуль начала переезда, перенесённый в него целиком: (прежний модуль, причина).
# Наследие прежнего модуля переходит только сюда и только с его предком: предок импортирован
# из того же модуля, из которого его брал прежний (по закреплённому снимку импортов на начало
# переезда), а прежний путь отдаёт тот же модуль, а не копию.
MOVED: dict[str, tuple[str, str]] = {
    "awgbot/bot/tg/session.py": (
        "awgbot.runtime.tgsession",
        "перенесён из awgbot/runtime/tgsession.py: сессия Bot API встраивает короткое соединение и "
        "повтор в make_request сессии aiogram — библиотека принимает сессию только её наследником"),
}
# импорты прежнего слоя на начало переезда (неизменный снимок, закреплён в test_arch_imports)
START_IMPORTS = ROOT / "tests" / "fixtures" / "arch_imports_legacy_start.txt"


def _files() -> list[Path]:
    return sorted(p for part in PARTS for p in (PKG / part).rglob("*.py") if "__pycache__" not in p.parts)


def _scan() -> dict[str, frozenset[str]]:
    out: dict[str, frozenset[str]] = {}
    for path in _files():
        hits = inherit_problems(path)
        if hits:
            out[path.relative_to(ROOT).as_posix()] = inherit_bases(hits)
    return out


def problems(found: dict[str, frozenset[str]], legacy: dict[str, frozenset[str]]) -> list[str]:
    return [f"{f}: {', '.join(sorted(bases - legacy.get(f, frozenset())))}"
            for f, bases in sorted(found.items()) if bases - legacy.get(f, frozenset())]


def stale(found: dict[str, frozenset[str]], legacy: dict[str, frozenset[str]]) -> list[str]:
    return [f"{f}: {', '.join(sorted(bases - found.get(f, frozenset())))}"
            for f, bases in sorted(legacy.items()) if bases - found.get(f, frozenset())]


def test_parts_inherit_only_data_types_and_exceptions():
    bad = problems(_scan(), LEGACY)
    assert not bad, ("наследование поведения в частях — собери композицией (зависимость аргументом "
                     "конструктора):\n" + "\n".join(bad))


def test_the_legacy_list_only_shrinks():
    old = stale(_scan(), LEGACY)
    assert not old, "предка в файле больше нет — сними из перечня:\n" + "\n".join(old)


def _old_file(module: str) -> str:
    return module.replace(".", "/") + ".py"


def imported_from(path: Path, src: str | None = None) -> dict[str, str]:
    """Имя в файле → модуль, из которого оно импортировано (`from M import имя`)."""
    tree = ast.parse(src if src is not None else path.read_text(encoding="utf-8"))
    return {a.asname or a.name: n.module for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and not n.level and n.module for a in n.names}


def admission(legacy: dict[str, frozenset[str]], moved: dict[str, tuple[str, str]], start: frozenset[str],
              start_imports: frozenset[str], sources) -> list[str]:
    """Почему строка наследия не положена: файл не с начала переезда и не перенесён по карте;
    прежний модуль карты — не с начала переезда; причина не «перенесён из <прежний файл>»;
    предок — не тот, что брал прежний модуль (`sources(файл)` — имя → модуль импорта); строка
    карты без наследия."""
    out: list[str] = []
    for f, bases in sorted(legacy.items()):
        if module_name(ROOT / f) in start:
            if f in moved:
                out.append(f"{f}: модуль начала переезда — в карте переноса ему не место")
            continue
        if f not in moved:
            out.append(f"{f}: наследие положено только модулю начала переезда или перенесённому из него по карте")
            continue
        old, why = moved[f]
        if old not in start:
            out.append(f"{f}: прежний модуль {old} — не с начала переезда")
        if not why.startswith(f"перенесён из {_old_file(old)}"):
            out.append(f"{f}: причина — «перенесён из {_old_file(old)}: …»")
        src = sources(f)
        for b in sorted(bases):
            if f"{old} -> {src.get(b)}" not in start_imports:
                out.append(f"{f}: предок {b} — не тот, что был у {old}")
    out += [f"{f}: в карте переноса, но наследия нет — сними из карты" for f in sorted(set(moved) - set(legacy))]
    return out


def test_only_modules_from_the_start_are_in_the_legacy_list():
    bad = admission(LEGACY, MOVED, start_modules(), frozenset(data_lines(START_IMPORTS)),
                    lambda f: imported_from(ROOT / f))
    assert not bad, "наследие положено только модулю, который был на начало переезда:\n" + "\n".join(bad)
    assert list(LEGACY) == sorted(LEGACY) and all(LEGACY.values())
    assert list(MOVED) == sorted(MOVED)


@pytest.mark.parametrize("new", sorted(MOVED))
def test_a_moved_module_is_the_same_module_on_its_old_path(new):
    """Перенос, а не копия: прежний путь отдаёт новый модуль — наследник один, и правка
    предка не расходится по двум местам."""
    old = MOVED[new][0]
    assert importlib.import_module(old) is importlib.import_module(module_name(ROOT / new))


def test_the_moved_map_admits_nothing_beyond_itself():
    """Сторож сторожа на подложенных примерах: карта пропускает только названный файл с предком
    прежнего модуля и причиной «перенесён из …»; остальное — провал."""
    start = frozenset({"awgbot.runtime.zzold", "awgbot.bot.filters"})
    imports = frozenset({"awgbot.runtime.zzold -> aiogram.zz"})
    sources = {"awgbot/bot/zz/new.py": {"ZzBase": "aiogram.zz", "Other": "aiogram.other"},
               "awgbot/bot/zz/stray.py": {"ZzBase": "aiogram.zz"}}.get
    why = "перенесён из awgbot/runtime/zzold.py: библиотека требует наследника"
    moved = {"awgbot/bot/zz/new.py": ("awgbot.runtime.zzold", why)}
    good = {"awgbot/bot/filters.py": frozenset({"BaseFilter"}), "awgbot/bot/zz/new.py": frozenset({"ZzBase"})}
    assert admission(good, moved, start, imports, sources) == []
    # файл вне карты — провал, даже с тем же предком
    assert admission({**good, "awgbot/bot/zz/stray.py": frozenset({"ZzBase"})}, moved, start, imports, sources)
    # предок, которого прежний модуль не брал
    assert admission({**good, "awgbot/bot/zz/new.py": frozenset({"ZzBase", "Other"})}, moved, start, imports, sources)
    # прежний модуль — не с начала переезда
    assert admission(good, {"awgbot/bot/zz/new.py": ("awgbot.runtime.zznew", why)}, start, imports, sources)
    # причина не о переносе из прежнего файла
    assert admission(good, {"awgbot/bot/zz/new.py": ("awgbot.runtime.zzold", "так удобнее")}, start, imports, sources)
    assert admission(good, {"awgbot/bot/zz/new.py": ("awgbot.runtime.zzold",
                                                     "перенесён из awgbot/runtime/other.py: …")}, start, imports, sources)
    # модуль начала переезда в карте и строка карты без наследия
    assert admission(good, {**moved, "awgbot/bot/filters.py": ("awgbot.runtime.zzold", why)}, start, imports, sources)
    assert admission({"awgbot/bot/filters.py": frozenset({"BaseFilter"})}, moved, start, imports, sources)
    # и сам скан: класс с чужим предком в файле вне перечня — красный
    src = "from aiogram.zz import ZzBase\nclass A(ZzBase):\n    pass\n"
    found = {"awgbot/bot/zz/stray.py": inherit_bases(inherit_problems(PKG / "bot" / "zz" / "stray.py", src))}
    assert problems(found, good) == ["awgbot/bot/zz/stray.py: ZzBase"]


def test_the_scan_has_classes_to_judge_in_every_part():
    """Сторож не зелёный по пустоте: в каждой части есть наследники, и
    разрешённые он пропускает по определению, а не потому что не видит."""
    for part in PARTS:
        heirs = [p for p in (PKG / part).rglob("*.py")
                 if any(isinstance(n, ast.ClassDef) and n.bases for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))))]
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
def test_data_types_and_exceptions_may_be_inherited(tmp_path, line):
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
])
def test_behaviour_is_not_inherited(line, base):
    hits = inherit_problems(PKG / "agent" / "zz.py", _HEAD + line + "\n")
    assert base in inherit_bases(hits), (line, hits)


def test_the_list_guards_catch_newcomers_new_bases_and_stale_lines():
    legacy = {"awgbot/bot/filters.py": frozenset({"BaseFilter"})}
    found = {"awgbot/bot/filters.py": frozenset({"BaseFilter"})}
    assert problems(found, legacy) == [] and stale(found, legacy) == []
    assert problems({**found, "awgbot/agent/zz.py": frozenset({"Plain"})}, legacy)
    assert problems({"awgbot/bot/filters.py": frozenset({"BaseFilter", "Plain"})}, legacy)
    assert stale({}, legacy)
    assert stale(found, {"awgbot/bot/filters.py": frozenset({"BaseFilter", "Filter"})})
