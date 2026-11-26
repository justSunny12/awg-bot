"""Помощники сторожей архитектуры (`tests5/arch/`).

Здесь то, что сторожа разбирают в дереве продукта:
- имя модуля и пакета файла, относительный импорт — от пакета файла;
- наследование не от типа данных и не от исключения: свой и импортированный из
  `awgbot` предок судится по определению, а не по названию;
- закрытые перечни «только вниз»: разбор дерева продукта один раз на прогон,
  место «файл:строка что», сверка найденного с перечнем и его потолком.
"""
from __future__ import annotations

import ast
import builtins
import functools
import typing
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "awgbot"


# ── имена модулей ───────────────────────────────────────────────────────────

def module_name(path: Path, root: Path = ROOT) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(path: Path, root: Path = ROOT) -> str:
    mod = module_name(path, root)
    return mod if path.name == "__init__.py" else mod.rpartition(".")[0]


def _relative(pkg: str, level: int, module: str | None) -> str:
    base = pkg.split(".") if pkg else []
    if level > 1:
        base = base[:len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


def data_lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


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
    tree = ast.parse(src if src is not None else path.read_text(encoding="utf-8"))
    pkg = package_of(path, root)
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
    for node in ast.walk(ast.parse(text)):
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


# ── закрытые перечни «только вниз» ──────────────────────────────────────────
# Сторож сверяет найденное в дереве продукта с закрытым перечнем и его потолком.
# Обе стороны закрыты: мест стало больше — новое нарушение; меньше — потолок
# опускается тем же коммитом, иначе запас молча съест следующая правка.

class Place(NamedTuple):
    file: str                 # путь от корня репозитория
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line} {self.what}"


@functools.lru_cache(maxsize=1)
def product_trees() -> dict[str, ast.Module]:
    """Разобранные файлы `awgbot/**` — один раз на процесс прогона: «путь от корня → дерево»."""
    return {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(encoding="utf-8"))
            for p in sorted(PKG.rglob("*.py"))}


def planted(**files: str) -> dict[str, ast.Module]:
    """Подложенные тексты вместо дерева продукта: имя аргумента — путь, где `__` стоит
    на месте `/` (`awgbot__agent__x__a="…"` → `awgbot/agent/x/a.py`; файл пакета —
    `awgbot__agent__x____init__` → `awgbot/agent/x/__init__.py`)."""
    return {name.replace("____init__", "\0").replace("__", "/").replace("\0", "/__init__") + ".py": ast.parse(src)
            for name, src in files.items()}


def closed_list_problems(found: typing.Iterable[str], path: Path, ceiling: int) -> tuple[str, str]:
    """(что выросло, что можно снять) — найденное против закрытого перечня `path` и его
    потолка: новой строки в коде нет в перечне или перечень длиннее потолка — выросло;
    строка перечня больше не находится или потолок выше перечня — снять и опустить."""
    listed = data_lines(path)
    got, name = set(found), path.relative_to(ROOT).as_posix()
    grown = [f"  нет в перечне {name}: {x}" for x in sorted(got - set(listed))]
    if len(listed) > ceiling or len(set(listed)) != len(listed):
        grown.append(f"  перечень {name} — {len(listed)} строк при потолке {ceiling}: он только убывает и без повторов")
    gone = [f"  больше не находится — сними строку из {name}: {x}" for x in sorted(set(listed) - got)]
    if len(listed) < ceiling:
        gone.append(f"  строк в {name} стало меньше — опусти потолок до {len(listed)} (записано {ceiling})")
    return "\n".join(grown), "\n".join(gone)
