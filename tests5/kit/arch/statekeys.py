"""Разбор кода для сторожа реестра владения (`tests5/arch/test_owners.py`): какие ключи состояния
называет продукт.

Модуль агента читает и пишет ключи своим швом состояния — объектом `State` в атрибуте `_state`
хранилища (`self._state.get / has / put / add / change / delete`, ключ — первым аргументом).
Ключ виден разбору, когда этот аргумент — литерал, константа (модуля, импортированная по имени,
атрибут импортированного модуля, переименованная константа другого модуля или одноимённая во
всём продукте), элемент константного перечня, f-строка с литеральным началом, «литеральное начало
+ хвост», вызов помощника слотового ключа или местная переменная, которой присвоено одно из
перечисленного. Всё остальное (ключ пришёл параметром) возвращается как «невидимое место» — их
перечень держит сам сторож.

Собранный ключ — литеральное начало и номер (`f"gw_join_{slot}"`, `"gwcfg_env_err_" + str(n)`) —
разбор отдаёт образцом с номером 1: запись реестра `имя_N` — шаблон, такой ключ находит её.

Хранилище, которое оборачивает шов (класс, держащий `State` ядра в своём атрибуте), может брать
имя ключа и номер слота отдельно (`text(name, slot)`, `put(name, value, slot)`): ключ слота лежит
как «имя_номер». Такие методы разбор узнаёт по подписи (первый параметр `name`, есть `slot`) и
видит их вызовы у приёмника `….state`, у местной переменной, которой он присвоен, и у `self`
внутри обёртки; передан номер — образец «имя_1», нет — само имя. Внутри обёртки вызов своего
метода с её же параметром `name` — проход насквозь, не место ключа: ключ назвал вызывающий.

Помощник модуля (функция верхнего уровня), который передаёт свой параметр шву или обёртке ключом,
— на один шаг: его вызовы, где на месте этого параметра стоит видимый ключ, — обращения с ключом
(`ack_put(ctx, "gwlink_lists", …, slot)`). Само место внутри помощника остаётся невидимым.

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
SEAM_STATE = "awgbot.agent.kernel.state"
# обёртка шва: приёмник вызова снаружи — атрибут `state`; пишущие методы — по имени
WRAP_RECEIVER = "state"
WRAP_WRITES = frozenset({"put", "put_json", "drop"})
# функции шва по соединению с одним ключом → место ключа среди аргументов
SEAM_KEY_ARG = {"get": 1, "has": 1, "put": 1, "add": 1, "change": 1, "delete": 1, "value_sql": 0}
# номер слота в образце собранного ключа: шаблон `_N` реестра ловит любой номер
SLOT_SAMPLE = "1"

Func = ast.FunctionDef | ast.AsyncFunctionDef


class Use(NamedTuple):
    where: str                # «файл::функция»
    line: int
    write: bool
    keys: tuple[str, ...]     # настоящие ключи-образцы; пусто — разбор ключа не увидел
    expr: str


def product_files(root: Path = ROOT) -> list[Path]:
    return [p for d in ("awgbot", "tools") for p in sorted((root / d).rglob("*.py")) if "__pycache__" not in p.parts]


def _targets(node: ast.Assign | ast.AnnAssign) -> list[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return [t.id if isinstance(t, ast.Name) else t.attr for t in targets if isinstance(t, (ast.Name, ast.Attribute))]


def _const_assigns(tree: ast.AST) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for name in _targets(node):
                out.setdefault(name, set()).add(node.value.value)
    return out


def _collection_assigns(tree: ast.AST) -> dict[str, set[str]]:
    """Константные перечни строк (`{"env": "…"}`, `("…", "…")`) → их строковые значения."""
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        value = node.value
        items = (value.values if isinstance(value, ast.Dict)
                 else value.elts if isinstance(value, (ast.Tuple, ast.List, ast.Set)) else None)
        if items and all(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in items):
            for name in _targets(node):
                out.setdefault(name, set()).update(str(v.value) for v in items if isinstance(v, ast.Constant))
    return out


def _alias_assigns(tree: ast.AST) -> dict[str, tuple[str, str]]:
    """`ИМЯ = модуль.ДРУГОЕ` → (модуль, ДРУГОЕ): константа другого модуля под своим именем."""
    out: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Attribute) \
                and isinstance(node.value.value, ast.Name):
            for name in _targets(node):
                out[name] = (node.value.value.id, node.value.attr)
    return out


def _is_const_name(name: str) -> bool:
    return name.lstrip("_").isupper()


def _func_at(funcs: list[Func], line: int) -> Func | None:
    inside = [f for f in funcs if f.lineno <= line <= (f.end_lineno or f.lineno)]
    return max(inside, key=lambda f: f.lineno) if inside else None


def _params(func: Func) -> list[str]:
    return [a.arg for a in (*func.args.posonlyargs, *func.args.args)]


def _wrappers(tree: ast.AST) -> list[tuple[ast.ClassDef, dict[str, int]]]:
    """Обёртки шва в файле: класс и его методы «имя ключа + номер слота» (метод → место `slot` среди
    аргументов вызова)."""
    seam = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == SEAM_STATE
            for a in n.names if a.name == "State"}
    out: list[tuple[ast.ClassDef, dict[str, int]]] = []
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        wraps = any(isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Call)
                    and isinstance(n.value.func, ast.Name) and n.value.func.id in seam
                    and any(isinstance(t, ast.Attribute) for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))
                    for n in ast.walk(cls))
        if not wraps:
            continue
        methods: dict[str, int] = {}
        for m in cls.body:
            if not isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            params = _params(m)[1:]
            if params and params[0] == "name" and "slot" in params:
                methods[m.name] = params.index("slot")
        if methods:
            out.append((cls, methods))
    return out


class _Blind(NamedTuple):
    """Помощник модуля, чей параметр уходит ключом: место параметра, ключ слота ли, запись ли."""
    at: int
    slotted: bool
    write: bool


class Scan:
    def __init__(self, root: Path = ROOT) -> None:
        self.root = root
        self.trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in product_files(root)}
        self.local = {p: _const_assigns(t) for p, t in self.trees.items()}
        self.lists = {p: _collection_assigns(t) for p, t in self.trees.items()}
        self.aliases = {p: _alias_assigns(t) for p, t in self.trees.items()}
        # имя, взятое импортом `from модуль import ИМЯ [as ДРУГОЕ]` → (файл модуля, имя в нём): одноимённые
        # константы разных модулей не смешиваются; `from пакет import модуль` и `import a.b as c` → файл модуля
        by_module = {".".join(p.relative_to(root).with_suffix("").parts): p for p in self.trees}
        self.imported: dict[Path, dict[str, tuple[Path, str]]] = {}
        self.modules: dict[Path, dict[str, Path]] = {}
        for p, t in self.trees.items():
            names: dict[str, tuple[Path, str]] = {}
            mods: dict[str, Path] = {}
            for node in ast.walk(t):
                if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    src = by_module.get(node.module) or by_module.get(node.module + ".__init__")
                    for a in node.names:
                        sub = by_module.get(f"{node.module}.{a.name}") or by_module.get(f"{node.module}.{a.name}.__init__")
                        if sub is not None:
                            mods[a.asname or a.name] = sub
                        elif src is not None:
                            names[a.asname or a.name] = (src, a.name)
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        sub = by_module.get(a.name)
                        if sub is not None and a.asname:
                            mods[a.asname] = sub
            self.imported[p] = names
            self.modules[p] = mods
        self.everywhere: dict[str, set[str]] = {}
        for consts in self.local.values():
            for name, values in consts.items():
                if _is_const_name(name):
                    self.everywhere.setdefault(name, set()).update(values)
        # методы обёрток по имени — для приёмника снаружи (тип его разбору не виден); внутри — методы своего класса
        self.wrap_methods: dict[str, int] = {}
        self.wrap_classes: dict[Path, list[tuple[ast.ClassDef, dict[str, int]]]] = {}
        for p, t in self.trees.items():
            found = _wrappers(t)
            for _cls, methods in found:
                for m, at in methods.items():
                    self.wrap_methods.setdefault(m, at)
            if found:
                self.wrap_classes[p] = found

    def _const(self, path: Path, name: str, *, anywhere: bool = True, depth: int = 0) -> set[str] | None:
        """Значения константы: своего модуля, переименованной константы другого модуля, взятой импортом,
        иначе (`anywhere`) — по имени во всём продукте; имён с разными значениями — все."""
        if not _is_const_name(name) or depth > 3:
            return None
        if name in self.local[path]:
            return self.local[path][name]
        alias = self.aliases[path].get(name)
        if alias is not None and alias[0] in self.modules[path]:
            return self._const(self.modules[path][alias[0]], alias[1], anywhere=False, depth=depth + 1)
        src = self.imported.get(path, {}).get(name)
        if src is not None:
            got = self._const(src[0], src[1], anywhere=False, depth=depth + 1)
            if got is not None:
                return got
        return self.everywhere.get(name) if anywhere else None

    def _list(self, path: Path, name: str) -> set[str] | None:
        if name in self.lists[path]:
            return self.lists[path][name]
        src = self.imported.get(path, {}).get(name)
        return self.lists[src[0]].get(src[1]) if src is not None else None

    def resolve(self, path: Path, node: ast.expr | None, func: ast.AST | None, depth: int = 0) -> set[str] | None:
        """Ключи-образцы выражения; None — не видно."""
        if isinstance(node, ast.Constant):
            return {node.value} if isinstance(node.value, str) else None
        if isinstance(node, ast.Attribute):
            base = node.value.id if isinstance(node.value, ast.Name) else None
            if base is not None and base in self.modules[path]:
                # атрибут импортированного модуля — только его константа: одноимённые других модулей не в счёт
                return self._const(self.modules[path][base], node.attr, anywhere=False)
            return self._const(path, node.attr)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            return self._list(path, node.value.id)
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
                heads = {h + k for h in heads for k in (known or {SLOT_SAMPLE})}
            return heads
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.resolve(path, node.left, func, depth + 1)
            if left is None:
                return None
            right = self.resolve(path, node.right, None, 1) if isinstance(node.right, (ast.Constant, ast.Name,
                                                                                        ast.Attribute)) else None
            return {v + r for v in left for r in (right or {SLOT_SAMPLE})}
        if isinstance(node, ast.Call) and node.args:
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name in SLOT_HELPERS and len(node.args) == 2:
                names = self.resolve(path, node.args[0], func, depth + 1)
                return None if names is None else {n.format(1) if "{}" in n else f"{n}_1" for n in names}
        return None

    def _wrap_at(self, path: Path, call: ast.Call, func: Func | None) -> int | None:
        """Место номера слота у вызова метода обёртки шва; не обёртка — None. Приёмник — `….state`,
        местная переменная с ним, `self` внутри обёртки (тогда — только методы её класса)."""
        assert isinstance(call.func, ast.Attribute)
        name, recv, line = call.func.attr, call.func.value, call.lineno
        if isinstance(recv, ast.Name) and recv.id == "self":
            return next((m[name] for c, m in self.wrap_classes.get(path, ())
                         if c.lineno <= line <= (c.end_lineno or c.lineno) and name in m), None)
        at = self.wrap_methods.get(name)
        return at if at is not None and self._wrap_receiver(recv, func) else None

    @staticmethod
    def _wrap_receiver(recv: ast.expr, func: Func | None) -> bool:
        if isinstance(recv, ast.Attribute):
            return recv.attr == WRAP_RECEIVER
        if not isinstance(recv, ast.Name):
            return False
        return func is not None and any(
            isinstance(n, ast.Assign) and isinstance(n.value, ast.Attribute) and n.value.attr == WRAP_RECEIVER
            and any(isinstance(t, ast.Name) and t.id == recv.id for t in n.targets) for n in ast.walk(func))

    def uses(self) -> Iterator[Use]:
        blind: dict[tuple[Path, str], _Blind] = {}
        for path, tree in self.trees.items():
            top = {id(n) for n in tree.body}
            for use, func, first, slotted in self._direct(path, tree):
                yield use
                if not use.keys and func is not None and id(func) in top and isinstance(first, ast.Name) \
                        and first.id in _params(func):
                    blind.setdefault((path, func.name), _Blind(_params(func).index(first.id), slotted, use.write))
        yield from self._passed(blind)

    def _passed(self, blind: dict[tuple[Path, str], _Blind]) -> Iterator[Use]:
        """Вызовы помощников, передающих параметр ключом, с видимым ключом на его месте."""
        for path, tree in self.trees.items():
            rel = path.relative_to(self.root).as_posix()
            funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            own = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                callee: tuple[Path, str] | None = None
                if isinstance(node.func, ast.Name):
                    callee = (path, node.func.id) if node.func.id in own else self.imported[path].get(node.func.id)
                elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                        and node.func.value.id in self.modules[path]:
                    callee = (self.modules[path][node.func.value.id], node.func.attr)
                hit = blind.get(callee) if callee is not None else None
                if hit is None or len(node.args) <= hit.at:
                    continue
                func = _func_at(funcs, node.lineno)
                keys = self.resolve(path, node.args[hit.at], func)
                if not keys:
                    continue
                keys = {f"{k}_{SLOT_SAMPLE}" for k in keys} if hit.slotted else keys
                yield Use(f"{rel}::{func.name if func else '<module>'}", node.lineno, hit.write, tuple(sorted(keys)),
                          ast.unparse(node.args[hit.at]))

    def _direct(self, path: Path, tree: ast.Module) -> Iterator[tuple[Use, Func | None, ast.expr, bool]]:
        """Обращения к шву и обёртке шва: (обращение, функция, выражение ключа, передан ли номер слота)."""
        rel = path.relative_to(self.root).as_posix()
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args and isinstance(node.func, ast.Attribute)):
                continue
            target = node.func
            func = _func_at(funcs, node.lineno)
            where = f"{rel}::{func.name if func else '<module>'}"
            if target.attr in CALLS and ast.unparse(target.value).split(".")[-1] in RECEIVERS:
                keys = self.resolve(path, node.args[0], func)
                yield (Use(where, node.lineno, target.attr in WRITES, tuple(sorted(keys or ())),
                           ast.unparse(node.args[0])), func, node.args[0], False)
                continue
            at = self._wrap_at(path, node, func)
            if at is None:
                continue
            first = node.args[0]
            if isinstance(target.value, ast.Name) and target.value.id == "self" and func is not None \
                    and isinstance(first, ast.Name) and first.id in _params(func):
                continue                          # проход насквозь обёртки: ключ назвал вызывающий
            keys = self.resolve(path, first, func)
            slotted = len(node.args) > at or any(kw.arg == "slot" for kw in node.keywords)
            if keys and slotted:
                keys = {f"{k}_{SLOT_SAMPLE}" for k in keys}
            yield (Use(where, node.lineno, target.attr in WRAP_WRITES, tuple(sorted(keys or ())), ast.unparse(first)),
                   func, first, slotted)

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
