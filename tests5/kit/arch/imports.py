"""Импорты файла: прямые, отложенные, относительные, строкой и цепочкой атрибутов до чужого закрытого."""
from __future__ import annotations

import ast
import typing
from pathlib import Path
from typing import NamedTuple

from .parts import (STDLIB, foreign_private, is_agent_contract, is_bot_agent_contract, is_core_contract,
                    is_core_shared_contract, is_heavy_common, part_of)
from .paths import ROOT, _is_module, _relative, module_name, package_of, parsed
from .syntax import _arg, _call_name, _import_time, _literal


# ── импорты ─────────────────────────────────────────────────────────────────


class Imp(NamedTuple):
    line: int
    target: str

_IMPORTERS = ("import_module", "__import__")

def _resolve_dotted(name: str, pkg: str) -> str:
    """`.store` / `..x.y` от пакета `pkg`, как это делает importlib."""
    level = len(name) - len(name.lstrip("."))
    return _relative(pkg, level, name[level:] or None)


def _dynamic(node: ast.Call, file_pkg: str) -> str | None:
    """Имя из `import_module(name, package)` / `__import__(name)` со строковыми
    литералами — позиционно или по имени. Относительное имя разрешается от
    названного пакета (`package=`), без него — от пакета файла."""
    if _call_name(node) not in _IMPORTERS:
        return None
    name = _literal(_arg(node, 0, "name"))
    if name is None:
        return None
    if not name.startswith("."):
        return name
    pkg_node = _arg(node, 1, "package") if _call_name(node) == "import_module" else None
    pkg = _literal(pkg_node) if pkg_node is not None else file_pkg
    return _resolve_dotted(name, pkg) if pkg is not None else None


def imports(path: Path, src: str | None = None, *, root: Path = ROOT) -> list[Imp]:
    """Каждый импорт файла: строка и импортируемый модуль. `from X import a`
    даёт `X.a`, если `a` — модуль в дереве `root`, иначе `X`. Сверх того —
    цепочки атрибутов от импортированных имён, упирающиеся в чужое хранилище
    или закрытое (см. `_chain_imports`)."""
    src = path.read_text(encoding="utf-8") if src is None else src
    pkg = package_of(path, root)
    tree = parsed(src)
    out: list[Imp] = []
    for node in ast.walk(tree):
        out.extend(_node_imports(node, pkg, root))
    out.extend(_chain_imports(tree, module_name(path, root), pkg, root))
    return out


def _node_imports(node: ast.AST, pkg: str, root: Path) -> list[Imp]:
    if isinstance(node, ast.Import):
        return [Imp(node.lineno, a.name) for a in node.names]
    if isinstance(node, ast.ImportFrom):
        head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
        # пакета нет на диске (модуль ещё не написан или подставной) — имя считается
        # подмодулем: «имя из __init__» здесь ничем не подтвердить
        unknown = not _is_module(head, root) and (root / head.split(".")[0]).is_dir()
        out = []
        for a in node.names:
            sub = f"{head}.{a.name}"
            out.append(Imp(node.lineno, sub if a.name != "*" and (unknown or _is_module(sub, root)) else head))
        return out
    if isinstance(node, ast.Call):
        name = _dynamic(node, pkg)
        if name is not None:
            return [Imp(node.lineno, name)]
    return []


def _forbidden_path(source: str, full: str) -> bool:
    """Путь цепочки или импортированного имени упирается в запретное: у чужого
    модуля своей части — не договор; из агента в core и из бота в агент — не договор."""
    if foreign_private(source, full, tail=True) is not None:
        return True
    if part_of(source) == "bot" and full.startswith("awgbot.agent."):
        return not is_bot_agent_contract(full, tail=True)
    return part_of(source) == "agent" and full.startswith("awgbot.core.") and not (
        is_core_contract(full, tail=True) or is_core_shared_contract(full))


def _chain_imports(tree: ast.AST, source: str, pkg: str, root: Path = ROOT) -> list[Imp]:
    """Цепочки атрибутов от имён, связанных импортом, развёрнутые в полный путь
    (`from awgbot.agent import devices` + `devices.store.x` → `awgbot.agent.devices.store.x`;
    `import awgbot.agent.devices.api` + `awgbot.agent.devices.store` — так же), и
    имена, взятые из модуля (`from awgbot.agent.devices.api import store` →
    `awgbot.agent.devices.api.store`). В счёт идут только те, что упираются в
    запретное у чужого модуля (`_forbidden_path`): остальное правило направления
    уже видит по самому импорту."""
    bound: dict[str, str] = {}
    out: list[Imp] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                bound[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            for a in node.names:
                if a.name == "*":
                    continue
                full = f"{head}.{a.name}"
                bound[a.asname or a.name] = full
                # имя из модуля (не подмодуль): сам импорт его не назвал
                if _is_module(head, root) and not _is_module(full, root) and _forbidden_path(source, full):
                    out.append(Imp(node.lineno, full))
    inner = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or id(node) in inner:
            continue                                      # только самая длинная цепочка
        attrs: list[str] = []
        cur: ast.expr = node
        while isinstance(cur, ast.Attribute):
            attrs.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name) and cur.id in bound:
            full = ".".join([bound[cur.id], *reversed(attrs)])
            if _forbidden_path(source, full):
                out.append(Imp(node.lineno, full))
    return out

def tree_imports(rel: str, tree: ast.AST, known: typing.Collection[str]) -> list[Imp]:
    """Импорты уже разобранного файла `rel` — как `imports`, но без цепочек атрибутов и
    без диска: модуль ли `X.a` из `from X import a`, решает набор путей `known`
    (ключи `product_trees()` или подложенных деревьев)."""
    pkg = ".".join(rel.split("/")[:-1])

    def is_module(name: str) -> bool:
        base = name.replace(".", "/")
        return f"{base}.py" in known or f"{base}/__init__.py" in known

    out: list[Imp] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [Imp(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            out += [Imp(node.lineno, f"{head}.{a.name}" if a.name != "*" and is_module(f"{head}.{a.name}") else head)
                    for a in node.names]
        elif isinstance(node, ast.Call):
            name = _dynamic(node, pkg)
            if name is not None:
                out.append(Imp(node.lineno, name))
    return out

# ── договор модуля агента ──────────────────────────────────────────────────

def contract_imports(path: Path, src: str | None = None, *, root: Path = ROOT,
                     prefix: str = "awgbot") -> list[str]:
    """Импорты уровня модуля в `api.py`/`model.py` агента, которых договору нельзя:
    можно стандартную библиотеку, `proto`, `common` (кроме config и settings, читающих
    окружение установки) и чужие `api`/`model` агента."""
    src = path.read_text(encoding="utf-8") if src is None else src
    pkg = package_of(path, root)
    out = []
    compound = (ast.If, ast.Try, ast.TryStar, ast.With, ast.For, ast.While, ast.ClassDef)
    for st in _import_time(parsed(src).body):
        nodes = [st] if isinstance(st, compound + (ast.Import, ast.ImportFrom)) else list(ast.walk(st))
        for imp in (i for n in nodes for i in _node_imports(n, pkg, root)):
            top, *rest = imp.target.split(".")
            if top in STDLIB and top != prefix:
                continue
            if top == prefix and rest and rest[0] in ("proto", "common") and not is_heavy_common(imp.target, prefix):
                continue
            if is_agent_contract(imp.target, prefix):
                continue
            out.append(f"{imp.line}: {imp.target}")
    return out
