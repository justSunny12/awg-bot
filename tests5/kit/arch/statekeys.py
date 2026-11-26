"""Разбор кода для сторожа реестра владения (`tests5/arch/test_owners.py`): какие ключи состояния
называет продукт.

Модуль агента читает и пишет ключи своим швом состояния — объектом `State` в атрибуте `_state`
хранилища (`self._state.get / has / put / add / change / delete`, ключ — первым аргументом).
Ключ виден разбору, когда этот аргумент — литерал, константа (модуля, импортированная по имени
или одноимённая во всём продукте), f-строка с литеральным началом, «константа + хвост», вызов
помощника слотового ключа или местная переменная, которой присвоено одно из перечисленного.
Всё остальное (ключ пришёл параметром) возвращается как «невидимое место» — их перечень держит
сам сторож.

Кроме шва модуля ключ называют функции шва по соединению (`awgbot/agent/kernel/state.py`:
`state.get(con, ключ)` …) — у операторов всей базы: `sql_keys()` собирает ключи, которые разбор
видит в них.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterator, NamedTuple

from .paths import ROOT

# шов модуля: приёмник — атрибут `_state`, ключ — первым аргументом
RECEIVERS = frozenset({"_state"})
CALLS = frozenset({"get", "has", "put", "add", "change", "delete"})
WRITES = frozenset({"put", "add", "change", "delete"})
# помощники слотового ключа: (имя, номер слота) → «имя_N» или шаблон с номером внутри
SLOT_HELPERS = frozenset({"key", "_gwlink_key", "_gw_slot_key", "slot_key"})
SEAM = "awgbot.agent.kernel"
# функции шва по соединению с одним ключом → место ключа среди аргументов
SEAM_KEY_ARG = {"get": 1, "has": 1, "put": 1, "add": 1, "change": 1, "delete": 1, "value_sql": 0}


class Use(NamedTuple):
    where: str                # «файл::функция»
    line: int
    write: bool
    keys: tuple[str, ...]     # настоящие ключи-образцы; пусто — разбор ключа не увидел
    expr: str


def product_files(root: Path = ROOT) -> list[Path]:
    return [p for d in ("awgbot", "tools") for p in sorted((root / d).rglob("*.py")) if "__pycache__" not in p.parts]


def _const_assigns(tree: ast.AST) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else None
                if name:
                    out.setdefault(name, set()).add(node.value.value)
    return out


def _is_const_name(name: str) -> bool:
    return name.lstrip("_").isupper()


def _func_at(funcs: list[ast.FunctionDef | ast.AsyncFunctionDef], line: int) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    inside = [f for f in funcs if f.lineno <= line <= (f.end_lineno or f.lineno)]
    return max(inside, key=lambda f: f.lineno) if inside else None


class Scan:
    def __init__(self, root: Path = ROOT) -> None:
        self.root = root
        self.trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in product_files(root)}
        self.local = {p: _const_assigns(t) for p, t in self.trees.items()}
        # имя, взятое импортом `from модуль import ИМЯ [as ДРУГОЕ]` → (файл модуля, имя в нём): одноимённые
        # константы разных модулей не смешиваются
        by_module = {".".join(p.relative_to(root).with_suffix("").parts): p for p in self.trees}
        self.imported: dict[Path, dict[str, tuple[Path, str]]] = {}
        for p, t in self.trees.items():
            names: dict[str, tuple[Path, str]] = {}
            for node in ast.walk(t):
                if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    src = by_module.get(node.module) or by_module.get(node.module + ".__init__")
                    if src is not None:
                        for a in node.names:
                            names[a.asname or a.name] = (src, a.name)
            self.imported[p] = names
        self.everywhere: dict[str, set[str]] = {}
        for consts in self.local.values():
            for name, values in consts.items():
                if _is_const_name(name):
                    self.everywhere.setdefault(name, set()).update(values)

    def _const(self, path: Path, name: str) -> set[str] | None:
        """Значения константы: своего модуля, взятой импортом, иначе — по имени во всём продукте;
        имён с разными значениями — все."""
        if not _is_const_name(name):
            return None
        if name in self.local[path]:
            return self.local[path][name]
        src = self.imported.get(path, {}).get(name)
        if src is not None and src[1] in self.local[src[0]]:
            return self.local[src[0]][src[1]]
        return self.everywhere.get(name)

    def resolve(self, path: Path, node: ast.expr | None, func: ast.AST | None, depth: int = 0) -> set[str] | None:
        """Ключи-образцы выражения; None — не видно."""
        if isinstance(node, ast.Constant):
            return {node.value} if isinstance(node.value, str) else None
        if isinstance(node, ast.Attribute):
            return self._const(path, node.attr)
        if isinstance(node, ast.Name):
            got = self._const(path, node.id)
            if got is not None or func is None or depth:
                return got
            assigned = [n.value for n in ast.walk(func) if isinstance(n, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets)]
            parts = [self.resolve(path, v, func, depth + 1) for v in assigned]
            if not parts or any(p is None for p in parts):
                return None
            return set().union(*[p for p in parts if p is not None])
        if isinstance(node, ast.JoinedStr):
            heads: set[str] = {""}
            for i, piece in enumerate(node.values):
                if isinstance(piece, ast.Constant):
                    heads = {h + str(piece.value) for h in heads}
                    continue
                inner = piece.value if isinstance(piece, ast.FormattedValue) else None
                known = self.resolve(path, inner, None, 1) if isinstance(inner, (ast.Name, ast.Attribute)) else None
                if known is None and i == 0:
                    return None                       # начало ключа — переменная: формы не видно
                heads = {h + k for h in heads for k in (known or {"1"})}
            return heads
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.resolve(path, node.left, func, depth + 1)
            return None if left is None else {v + "x" for v in left}
        if isinstance(node, ast.Call) and node.args:
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name in SLOT_HELPERS and len(node.args) == 2:
                names = self.resolve(path, node.args[0], func, depth + 1)
                return None if names is None else {n.format(1) if "{}" in n else f"{n}_1" for n in names}
        return None

    def uses(self) -> Iterator[Use]:
        for path, tree in self.trees.items():
            rel = path.relative_to(self.root).as_posix()
            funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and node.args and isinstance(node.func, ast.Attribute)):
                    continue
                target = node.func
                if target.attr not in CALLS or ast.unparse(target.value).split(".")[-1] not in RECEIVERS:
                    continue
                func = _func_at(funcs, node.lineno)
                keys = self.resolve(path, node.args[0], func)
                yield Use(f"{rel}::{func.name if func else '<module>'}", node.lineno, target.attr in WRITES,
                          tuple(sorted(keys or ())), ast.unparse(node.args[0]))

    def sql_keys(self) -> set[str]:
        """Ключи, названные в обращениях к функциям шва по соединению."""
        out: set[str] = set()
        for path, tree in self.trees.items():
            names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == SEAM
                     for a in n.names if a.name == "state"}
            if not names:
                continue
            funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name) and node.func.value.id in names):
                    continue
                at = SEAM_KEY_ARG.get(node.func.attr)
                if at is None or len(node.args) <= at:
                    continue
                arg = node.args[at]
                # атрибут чужого объекта (`p.PREFIX`) разбор знает только по имени: одноимённые константы
                # других модулей дали бы ключи, которых нет
                named = [n.attr for n in ast.walk(arg) if isinstance(n, ast.Attribute)]
                if any(len(self._const(path, name) or ()) != 1 for name in named):
                    continue
                out.update(self.resolve(path, arg, _func_at(funcs, node.lineno)) or ())
        return out


def live_forms(path: Path) -> list[str]:
    """Формы ключей из съёмки живых хостов — настоящими ключами-образцами. Обёртка съёмки
    заменила каждую цифру на N: у `rt_src_badN` это цифра имени (2), у прочих — номер."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        out.append(live_key(line.split()[0]))
    return out


def live_key(form: str) -> str:
    """Форма съёмки живого хоста — настоящим ключом-образцом."""
    return form.replace("rt_src_badN", "rt_src_bad2").replace("N", "1").replace("<h>", "0a1b2c")
