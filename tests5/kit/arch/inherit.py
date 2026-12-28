"""Наследование — только типы данных и исключения."""
from __future__ import annotations

import ast
import builtins
import functools
from pathlib import Path
from typing import NamedTuple

from .paths import ROOT, _relative, package_of, parsed


# ── наследование — только типы данных и исключения ──────────────────────────
# Поведение собирается композицией (зависимости — аргументами конструктора):
# наследник чужого класса получает его внутренности мимо договора. Типам данных
# и исключениям наследование положено: перечисление, запись, протокол, отказ.

DATA_BASES = frozenset({"Protocol", "Generic", "NamedTuple", "TypedDict",
                        "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"})
EXCEPTION_BASES = frozenset(n for n, o in vars(builtins).items()
                            if isinstance(o, type) and issubclass(o, BaseException))
_INHERIT_DEPTH = 8


def _base_tail(base: ast.expr) -> str | None:
    if isinstance(base, ast.Subscript):                 # Generic[T], Protocol[T]
        base = base.value
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return None


def _is_dataclass(cls: ast.ClassDef) -> bool:
    for d in cls.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        if (isinstance(d, ast.Name) and d.id == "dataclass") or (isinstance(d, ast.Attribute) and d.attr == "dataclass"):
            return True
    return False


class _Classes(NamedTuple):
    local: dict[str, ast.ClassDef]
    imported: dict[str, tuple[str, str]]               # имя в файле → (модуль, имя в нём)


def _classes_of(path: Path, src: str | None, root: Path) -> _Classes:
    return _classes(src if src is not None else path.read_text(encoding="utf-8"), package_of(path, root))


@functools.cache
def _classes(src: str, pkg: str) -> _Classes:
    """Память — по тексту: предка каждого класса ищут в его модуле, и общие модули спрашивают сотни раз. Ответ только
    читают."""
    tree = parsed(src)
    local = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    imported: dict[str, tuple[str, str]] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            mod = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
            for a in n.names:
                imported[a.asname or a.name] = (mod, a.name)
    return _Classes(local, imported)


def _module_file(module: str, root: Path) -> Path | None:
    base = root.joinpath(*module.split("."))
    for cand in (base.with_suffix(".py"), base / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def _data_class(name: str, ctx: _Classes, root: Path, depth: int) -> bool:
    """Класс `name`, видимый из файла, — тип данных или исключение: запись
    (`dataclass`) без посторонних предков или наследник разрешённых предков."""
    if depth > _INHERIT_DEPTH:
        return False
    cls = ctx.local.get(name)
    if cls is not None:
        if not cls.bases:
            return _is_dataclass(cls)
        return all(_base_ok(b, ctx, root, depth + 1) for b in cls.bases)
    if name in ctx.imported:
        module, orig = ctx.imported[name]
        path = _module_file(module, root)
        if path is not None:
            return _data_class(orig, _classes_of(path, None, root), root, depth + 1)
    return False


def _base_ok(base: ast.expr, ctx: _Classes, root: Path, depth: int = 0) -> bool:
    tail = _base_tail(base)
    if tail is None:
        return False
    plain = base.value if isinstance(base, ast.Subscript) else base
    if isinstance(plain, ast.Name) and (tail in ctx.local or tail in ctx.imported and _module_file(ctx.imported[tail][0], root)):
        return _data_class(tail, ctx, root, depth)      # своё имя судится по определению, а не по названию
    return tail in DATA_BASES or tail in EXCEPTION_BASES


def inherit_problems(path: Path, src: str | None = None, *, root: Path = ROOT) -> list[str]:
    """«строка: class Имя(предок) — …» каждого наследования не от типа данных и
    не от исключения в файле; метакласс — тоже попадание."""
    text = src if src is not None else path.read_text(encoding="utf-8")
    ctx = _classes_of(path, text, root)
    out: list[str] = []
    for node in ast.walk(parsed(text)):
        if not isinstance(node, ast.ClassDef):
            continue
        for b in node.bases:
            if not _base_ok(b, ctx, root):
                out.append(f"{node.lineno}: class {node.name}({ast.unparse(b)}) — "
                           "наследование только для типов данных и исключений")
        for kw in node.keywords:
            if kw.arg == "metaclass":
                out.append(f"{node.lineno}: class {node.name}(metaclass={ast.unparse(kw.value)}) — метакласс")
    return out


def inherit_bases(hits: list[str]) -> frozenset[str]:
    """Предки из попаданий `inherit_problems` — то, что перечисляет строка наследия."""
    return frozenset(h.split("(", 1)[1].split(") — ", 1)[0] for h in hits)
