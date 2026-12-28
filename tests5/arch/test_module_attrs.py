"""Обращение к имени модуля, которого в модуле нет, при импорте внутри функции.

Строгая проверка типов такие обращения ловит, но часть перенесённых тел идёт мимо неё (перечень
`ignore_errors` в mypy.ini), а импорт внутри функции исполняется только в тот момент, когда функция
позвана, — на старте процесса ошибка не видна. Сторож читает исходники: у каждого
`from awgbot… import модуль` внутри функции каждое обращение `модуль.имя` в этой функции должно
находить `имя` на верхнем уровне исходника модуля.

Цена ошибки: ключ подписи канала спрашивался у модуля словаря канала, а после переноса он лежит в
модуле ключей — канал не открывался ни разу; узнали об этом только на стенде.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

from tests5.kit.arch import parsed


ROOT = Path(__file__).resolve().parents[2]
# признаки модуля, чьи имена по исходнику не перечислить: отдаёт имена лениво или подменяет себя
_DYNAMIC = ("__getattr__", "sys.modules[__name__]", "globals()", "import *")


def _names(mod: str, cache: dict[str, set[str] | None]) -> set[str] | None:
    """Имена верхнего уровня модуля по исходнику; None — модуль не найден или его имена не перечислить."""
    if mod in cache:
        return cache[mod]
    base = ROOT / mod.replace(".", "/")
    path = base.with_suffix(".py") if base.with_suffix(".py").exists() else base / "__init__.py"
    if not path.exists():
        cache[mod] = None
        return None
    src = path.read_text(encoding="utf-8")
    if any(mark in src for mark in _DYNAMIC):
        cache[mod] = None
        return None
    out: set[str] = set()
    for top in parsed(src).body:
        for node in ast.walk(top) if isinstance(top, (ast.If, ast.Try)) else [top]:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(node.name)
            elif isinstance(node, ast.Assign):
                out |= {x.id for tg in node.targets for x in ast.walk(tg) if isinstance(x, ast.Name)}
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                out.add(node.target.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                out |= {(a.asname or a.name).split(".")[0] for a in node.names}
    if path.name == "__init__.py":
        out |= {child.stem for child in path.parent.iterdir()}
    cache[mod] = out
    return out


def _missing(path: Path, cache: dict[str, set[str] | None]) -> list[str]:
    bad: list[str] = []
    for fn in ast.walk(parsed(path.read_text(encoding="utf-8"))):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        mods: dict[str, str] = {}
        for node in ast.walk(fn):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("awgbot") and not node.level:
                for a in node.names:
                    if _names(f"{node.module}.{a.name}", cache) is not None:
                        mods[a.asname or a.name] = f"{node.module}.{a.name}"
        if not mods:
            continue
        stored = {x.id for x in ast.walk(fn) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
        for node in ast.walk(fn):
            if (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name)
                    and node.value.id in mods and node.value.id not in stored and not node.attr.startswith("__")):
                have = _names(mods[node.value.id], cache)
                if have is not None and node.attr not in have:
                    bad.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}: "
                               f"{node.value.id}.{node.attr} — нет в {mods[node.value.id]}")
    return bad


def test_a_module_imported_inside_a_function_has_every_name_asked_of_it():
    cache: dict[str, set[str] | None] = {}
    bad = sorted({line for top in ("awgbot", "tools") for path in sorted((ROOT / top).rglob("*.py"))
                  for line in _missing(path, cache)})
    assert bad == [], "имени нет в модуле:\n" + "\n".join(bad)


def test_the_guard_sees_a_missing_name(tmp_path, monkeypatch):
    """Сторож сам ловит то, ради чего стоит: имя, которого в модуле нет, — и не ловит то, что есть."""
    pkg = tmp_path / "awgbot" / "probe"
    pkg.mkdir(parents=True)
    (pkg / "words.py").write_text("PRESENT = 1\n", encoding="utf-8")
    caller = tmp_path / "caller.py"
    caller.write_text("def f():\n    from awgbot.probe import words\n    return words.PRESENT, words.ABSENT\n",
                      encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    bad = _missing(caller, {})
    assert len(bad) == 1 and "words.ABSENT" in bad[0], bad


def test_the_walk_sees_modules_imported_inside_functions():
    """Сторож не зелёный по пустоте: в коде есть функции с импортом модуля `awgbot`, чьи имена
    сторож перечисляет, — ему есть что сверять."""
    cache: dict[str, set[str] | None] = {}
    seen = 0
    for top in ("awgbot", "tools"):
        for path in sorted((ROOT / top).rglob("*.py")):
            for fn in ast.walk(parsed(path.read_text(encoding="utf-8"))):
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    seen += sum(1 for n in ast.walk(fn) if isinstance(n, ast.ImportFrom) and n.module
                                and n.module.startswith("awgbot") and not n.level
                                and any(_names(f"{n.module}.{a.name}", cache) is not None for a in n.names))
    assert seen >= 10, f"импортов модуля внутри функций найдено {seen}"
