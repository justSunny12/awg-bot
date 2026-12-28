"""Обращения к механике загрузки и исполнения кода."""
from __future__ import annotations

import ast
from pathlib import Path

from .paths import parsed
from .syntax import _arg, _call_name, _literal


# ── механика загрузки кода ──────────────────────────────────────────────────
#
# В частях proto, core, agent, render, common запрещено само обращение к
# механике загрузки и исполнения кода — в любой форме: перечислять приёмы обхода
# бесполезно, их бесконечно много. Исключения — перечнем «файл: что и зачем»
# в tests5/arch/loader_exceptions.txt (test_imports_loader.py).
# Это растяжка против невнимательности, а не барьер против намеренного обхода:
# статический разбор не остановит того, кто обходит его нарочно, — от этого
# защищает ревью. Сторож ловит то, что пишется по привычке или по подсказке
# поиска, и делает исключение видимым в диффе.

# модули, импорт которых (и подмодулей) — уже обращение к загрузке кода
LOADER_MODULES = frozenset({"importlib", "imp", "zipimport", "pkgutil", "runpy", "builtins", "pydoc",
                            "code", "codeop", "marshal"})
# те из них, чьё голое имя в коде однозначно (у `code`, `imp` — обычные имена переменных)
_LOADER_MODULE_NAMES = LOADER_MODULES - {"code", "codeop", "imp"}
# имена, обращение к которым — исполнение кода или доступ к загрузчику
LOADER_NAMES = frozenset({"__import__", "__builtins__", "__loader__", "__spec__", "exec", "eval", "compile"})
# атрибуты механики загрузки, на чём бы они ни висели
LOADER_ATTRS = frozenset({"__import__", "__builtins__", "__loader__", "__spec__", "__code__", "CodeType",
                          "import_module", "exec_module", "load_module", "module_from_spec", "find_spec",
                          "find_module", "find_loader", "spec_from_file_location", "spec_from_loader",
                          "zipimporter", "run_module", "run_path", "resolve_name"})
LOADER_STRINGS = LOADER_NAMES | LOADER_ATTRS
# вызовы, чей строковый аргумент — имя атрибута или ключ
_STRING_ACCESS = frozenset({"getattr", "setattr", "hasattr", "delattr", "attrgetter", "methodcaller",
                            "itemgetter", "__getattribute__", "__getattr__", "__getitem__", "get", "pop",
                            "setdefault"})


def _mentions(node: ast.AST, names: set[str]) -> bool:
    return any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(node))


def _loader_module(name: str | None) -> str | None:
    top = (name or "").split(".")[0]
    return top if top in LOADER_MODULES else None


def dynamic_tricks(path: Path, src: str | None = None) -> list[str]:
    """«строка: что (как)» каждого обращения к механике загрузки кода в файле:
    импорт `importlib` (и подмодулей), `imp`, `zipimport`, `pkgutil`, `runpy`,
    `builtins`, `pydoc`, `code`, `codeop`, `marshal`; имена `__import__`,
    `__builtins__`, `__loader__`, `__spec__`, `exec`, `eval`, `compile`; атрибуты
    загрузчика (`import_module`, `exec_module`, `find_spec`, …) на чём угодно;
    `sys.modules` — атрибутом, импортом имени, `getattr`/`vars`/`__dict__`;
    те же имена строкой в `getattr`/`attrgetter`/подписке. Токен до скобки —
    то, что сверяется с перечнем исключений."""
    src = path.read_text(encoding="utf-8") if src is None else src
    tree = parsed(src)
    sys_names = {"sys"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                           for a in n.names if a.name == "sys" and a.asname}
    out: list[str] = []

    def hit(node: ast.AST, token: str, how: str) -> None:
        out.append(f"{getattr(node, 'lineno', 0)}: {token} ({how})")

    def strings(node: ast.Call) -> list[str]:
        return [a.value for a in [*node.args, *(k.value for k in node.keywords)]
                if isinstance(a, ast.Constant) and isinstance(a.value, str)]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if _loader_module(a.name):
                    hit(node, _loader_module(a.name) or "", "импорт")
                if a.asname in LOADER_NAMES:
                    hit(node, a.asname or "", "имя импорта")
        elif isinstance(node, ast.ImportFrom):
            if not node.level and _loader_module(node.module):
                hit(node, _loader_module(node.module) or "", "импорт")
            for a in node.names:
                if node.module == "sys" and not node.level and a.name in ("modules", "*"):
                    hit(node, "sys.modules", "импорт имени")
                if a.name in LOADER_STRINGS or a.asname in LOADER_NAMES:
                    hit(node, a.asname if a.asname in LOADER_NAMES else a.name, "импорт имени")
        elif isinstance(node, ast.Name):
            if node.id in LOADER_NAMES:
                hit(node, node.id, "имя")
            elif node.id in _LOADER_MODULE_NAMES:
                hit(node, node.id, "имя модуля")
        elif isinstance(node, ast.Attribute):
            if node.attr in LOADER_ATTRS:
                hit(node, node.attr, "атрибут")
            elif node.attr in ("modules", "__dict__") and _mentions(node.value, sys_names):
                hit(node, "sys.modules", f"sys.{node.attr}")
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _STRING_ACCESS:
                for s in strings(node):
                    if s in LOADER_STRINGS:
                        hit(node, s, f"строкой в {name}")
                    elif s == "modules" and (name in ("attrgetter", "methodcaller")
                                             or any(_mentions(a, sys_names) for a in node.args)):
                        hit(node, "sys.modules", f"строкой в {name}")
            if name in ("getattr", "vars") and node.args and _mentions(node.args[0], sys_names) \
                    and (name == "vars" or _literal(_arg(node, 1, "name")) is None):
                hit(node, "sys.modules", f"{name}(sys, …)")
        elif isinstance(node, ast.Subscript):
            key = _literal(node.slice)
            if key in LOADER_STRINGS:
                hit(node, key or "", "строкой в подписке")
            elif key == "modules" and _mentions(node.value, sys_names):
                hit(node, "sys.modules", "строкой в подписке")
    return out


def loader_tokens(hits: list[str]) -> frozenset[str]:
    """Токены попаданий `dynamic_tricks` — то, что перечисляет исключение."""
    return frozenset(h.split(": ", 1)[1].split(" (", 1)[0] for h in hits)
