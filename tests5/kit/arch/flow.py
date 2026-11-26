"""Что лежит в словаре, отданном вызову, и что стоит за значением — внутри одного файла."""
from __future__ import annotations

import ast
import functools
import typing
from typing import Any

from .paths import _is_product, product_trees
from .syntax import last_name


# ── что лежит в словаре, отданном вызову ────────────────────────────────────
# Поля события и данные отказа редко собираются литералом на месте вызова: словарь заводят
# именем и дописывают по ключу, получают от функции того же файла, принимают параметром и
# вливают в другой словарь. Разбор идёт по этим формам внутри одного файла.

_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_SELF = ("self", "cls")


def _key(node: ast.expr) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else "?"


class Flow:
    """Откуда в файле берутся значения: ключи и значения словаря, названного выражением
    (`parts`), выражения, присвоенные имени (`sources`), и то, чем значение может оказаться
    (`behind`), — по присваиваниям в функции и во внешних от неё, по `return` функции того же
    файла, по значениям параметров по умолчанию и по аргументам вызовов."""

    _DEPTH = 6

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self._up: dict[int, ast.AST] = {}
        self._defs: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        self._calls: dict[str, list[ast.Call]] = {}          # имя функции → вызовы, где она названа
        self._own: dict[int, list[ast.AST]] = {}
        self._binds: dict[int, dict[str, list[ast.expr]]] = {}
        self._writes: dict[int, dict[str, list[tuple[str, Any]]]] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self._up[id(child)] = node
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._defs.setdefault(node.name, []).append(node)
            elif isinstance(node, ast.Call):
                for name in {last_name(node.func), *(last_name(a) for a in node.args)} - {""}:
                    self._calls.setdefault(name, []).append(node)

    def scope(self, node: ast.AST) -> ast.AST:
        """Функция (или модуль), в теле которой стоит узел."""
        cur = self._up.get(id(node))
        while cur is not None and not isinstance(cur, (*_FUNCS, ast.Module)):
            cur = self._up.get(id(cur))
        return cur if cur is not None else self.tree

    def own(self, scope: ast.AST) -> list[ast.AST]:
        """Узлы тела области без тел вложенных функций."""
        if id(scope) not in self._own:
            out, stack = [], list(ast.iter_child_nodes(scope))
            while stack:
                node = stack.pop()
                out.append(node)
                if not isinstance(node, _FUNCS):
                    stack += list(ast.iter_child_nodes(node))
            self._own[id(scope)] = out
        return self._own[id(scope)]

    def _index(self, scope: ast.AST) -> None:
        """Что в области присвоено именам (`_binds`) и что дописано в словари под именами
        (`_writes`: «целиком», «по ключу», «парами»)."""
        binds: dict[str, list[ast.expr]] = {}
        writes: dict[str, list[tuple[str, Any]]] = {}
        for node in self.own(scope):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        binds.setdefault(t.id, []).append(node.value)
                        writes.setdefault(t.id, []).append(("all", node.value))
                    elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
                        writes.setdefault(t.value.id, []).append(("item", (_key(t.slice), node.value)))
            elif (isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None
                  and isinstance(node.target, ast.Name)):
                binds.setdefault(node.target.id, []).append(node.value)
                writes.setdefault(node.target.id, []).append(("all", node.value))
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name)):
                if node.func.attr == "update":
                    w = writes.setdefault(node.func.value.id, [])
                    w += [("all", a) for a in node.args]
                    w.append(("pairs", node.keywords))
                elif node.func.attr == "setdefault" and len(node.args) == 2:
                    writes.setdefault(node.func.value.id, []).append(("item", (_key(node.args[0]), node.args[1])))
        self._binds[id(scope)], self._writes[id(scope)] = binds, writes

    @staticmethod
    def params(fn: ast.AST) -> list[str]:
        if not isinstance(fn, _FUNCS):
            return []
        a = fn.args
        return [p.arg for p in (*a.posonlyargs, *a.args, *a.kwonlyargs)]

    @staticmethod
    def _default(fn: ast.AST, name: str) -> list[ast.expr]:
        """Значение параметра по умолчанию (`lambda f=поля: …`)."""
        if not isinstance(fn, _FUNCS):
            return []
        a = fn.args
        pos = [*a.posonlyargs, *a.args]
        pairs = list(zip(pos[len(pos) - len(a.defaults):], a.defaults)) + [
            (p, d) for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
        return [d for p, d in pairs if p.arg == name]

    def _passed(self, fn: ast.AST, name: str) -> list[ast.expr]:
        """Чем вызовы функции в этом файле наполняют её параметр `name` — и прямые, и
        передачей функции на исполнение (`to_thread(f, …)`, `partial(f, …)`)."""
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return []
        pos = [p.arg for p in (*fn.args.posonlyargs, *fn.args.args)]
        method = bool(pos) and pos[0] in _SELF
        out: list[ast.expr] = []
        for call in self._calls.get(fn.name, ()):
            f = call.func
            args = list(call.args)
            if last_name(f) == fn.name:
                shift = 1 if method and isinstance(f, ast.Attribute) else 0
            else:
                at = next(i for i, x in enumerate(args) if last_name(x) == fn.name)
                shift, args = (1 if method and isinstance(args[at], ast.Attribute) else 0), args[at + 1:]
            if name in pos and 0 <= pos.index(name) - shift < len(args):
                out.append(args[pos.index(name) - shift])
            out += [k.value for k in call.keywords if k.arg == name]
        return out

    def _given(self, scope: ast.AST, name: str) -> list[ast.expr]:
        return self._default(scope, name) + self._passed(scope, name) if name in self.params(scope) else []

    def sources(self, expr: ast.expr, depth: int = 0) -> list[ast.expr]:
        """Имя — выражения, которые ему присваивали (в своей функции и во внешних), а у
        параметра — значение по умолчанию и аргументы вызовов; иное выражение — оно само.
        Не нашлось — само имя."""
        if not isinstance(expr, ast.Name) or depth > self._DEPTH:
            return [expr]
        found: list[ast.expr] = []
        scope: ast.AST | None = self.scope(expr)
        while scope is not None and not found:
            if id(scope) not in self._binds:
                self._index(scope)
            found = self._binds[id(scope)].get(expr.id, []) or self._given(scope, expr.id)
            if expr.id in self.params(scope):
                break
            scope = None if isinstance(scope, ast.Module) else self.scope(scope)
        out: list[ast.expr] = []
        for one in found:
            out += self.sources(one, depth + 1) if isinstance(one, ast.Name) and one is not expr else [one]
        return out or [expr]

    def behind(self, expr: ast.expr, depth: int = 0) -> list[ast.expr]:
        """Выражения, которыми может оказаться значение: у имени — присвоенное, у вызова
        функции этого файла — то, что она возвращает, у выбора — обе ветки."""
        if depth > self._DEPTH:
            return [expr]
        out: list[ast.expr] = []
        for src in self.sources(expr) if isinstance(expr, ast.Name) else [expr]:
            if isinstance(src, ast.Call) and last_name(src.func) in self._defs:
                for fn in self._defs[last_name(src.func)]:
                    for node in self.own(fn):
                        if isinstance(node, ast.Return) and node.value is not None:
                            out += self.behind(node.value, depth + 1)
            elif isinstance(src, ast.IfExp):
                out += self.behind(src.body, depth + 1) + self.behind(src.orelse, depth + 1)
            elif isinstance(src, ast.Name) and src is not expr:
                out += self.behind(src, depth + 1)
            else:
                out.append(src)
        return out

    def parts(self, expr: ast.expr | None, depth: int = 0,
              seen: set[int] | None = None) -> tuple[list[tuple[str, ast.expr]], list[ast.expr]]:
        """(пары «ключ, значение», неразобранное) словаря, названного выражением. Ключ не
        литералом — `?`. Неразобранное — то, что в словарь влито, а что в нём — не видно
        (чужой словарь, ответ функции другого файла)."""
        items: list[tuple[str, ast.expr]] = []
        opaque: list[ast.expr] = []
        seen = set() if seen is None else seen
        if expr is None or (isinstance(expr, ast.Constant) and expr.value is None):
            return items, opaque
        if depth > self._DEPTH or id(expr) in seen:
            return items, opaque
        seen.add(id(expr))

        def more(node: ast.expr | None) -> None:
            got = self.parts(node, depth + 1, seen)
            items.extend(got[0])
            opaque.extend(got[1])

        def pairs(keywords: list[ast.keyword]) -> None:
            for kw in keywords:
                if kw.arg is None:
                    more(kw.value)
                else:
                    items.append((kw.arg, kw.value))

        if isinstance(expr, ast.Dict):
            for k, v in zip(expr.keys, expr.values):
                if k is None:
                    more(v)
                else:
                    items.append((_key(k), v))
        elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "dict":
            for a in expr.args:
                more(a)
            pairs(expr.keywords)
        elif isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
            more(expr.left)
            more(expr.right)
        elif isinstance(expr, ast.IfExp):
            more(expr.body)
            more(expr.orelse)
        elif isinstance(expr, ast.BoolOp):
            for v in expr.values:
                more(v)
        elif isinstance(expr, ast.DictComp):
            items.append(("?", expr.value))
        elif isinstance(expr, ast.Name):
            scope: ast.AST | None = self.scope(expr)
            while scope is not None:
                if id(scope) not in self._writes:
                    self._index(scope)
                written = self._writes[id(scope)].get(expr.id, [])
                for how, what in written:
                    if how == "all":
                        more(what)
                    elif how == "item":
                        items.append(what)
                    else:
                        pairs(what)
                given = [] if written else self._given(scope, expr.id)
                for arg in given:
                    more(arg)
                if written or given:
                    break
                scope = None if isinstance(scope, ast.Module) else self.scope(scope)
            if scope is None:
                opaque.append(expr)
        elif (isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Constant)
              and isinstance(expr.slice.value, int)):
            rows = [b for b in self.behind(expr.value) if isinstance(b, (ast.Tuple, ast.List))
                    and -len(b.elts) <= expr.slice.value < len(b.elts)]
            for row in rows:                                # `поля, тихо = …` одним кортежем
                more(row.elts[expr.slice.value])
            if not rows:
                opaque.append(expr)
        elif isinstance(expr, ast.Call) and last_name(expr.func) in self._defs:
            for fn in self._defs[last_name(expr.func)]:
                for node in self.own(fn):
                    if isinstance(node, ast.Return):
                        more(node.value)
        else:
            opaque.append(expr)
        return items, opaque


def _picked(node: ast.AST) -> tuple[ast.Name, str] | None:
    """`имя["ключ"]` и `имя.get("ключ")` — (имя, ключ)."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        key: ast.AST | None = node.slice
        base = node.value
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
          and isinstance(node.func.value, ast.Name) and node.args):
        key, base = node.args[0], node.func.value
    else:
        return None
    return (base, key.value) if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


def reach(flow: Flow, value: ast.expr, depth: int = 3) -> list[ast.expr]:
    """Значение и то, что за ним стоит: присвоенное именам в нём и возвращённое функциями
    этого файла, которые в нём вызваны (до `depth` шагов). У взятого по ключу из словаря,
    собранного в этом файле, — только значение этого ключа, а не весь словарь; за имя, у
    которого берут атрибут или элемент по номеру, разбор не заходит."""
    out, seen, queue = [value], {id(value)}, [(value, 0)]

    def add(found: list[ast.expr], d: int) -> None:
        for src in found:
            if id(src) not in seen:
                seen.add(id(src))
                out.append(src)
                queue.append((src, d + 1))

    while queue:
        top, d = queue.pop()
        if d >= depth:
            continue
        stack: list[ast.AST] = [top]
        while stack:
            n = stack.pop()
            picked = _picked(n)
            mine = [v for k, v in flow.parts(picked[0])[0] if k == picked[1]] if picked else []
            if mine:
                add(mine, d)
                continue
            if (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)) or isinstance(n, ast.Call):
                add([s for s in flow.behind(n) if s is not n], d)
            whole = not (isinstance(n, ast.Attribute) or (isinstance(n, ast.Subscript)
                                                          and not isinstance(n.slice, ast.Slice)))
            # `имя.поле` и `имя[номер]` — другое значение, чем само имя: за имя не заходим
            stack += [c for c in ast.iter_child_nodes(n) if whole or not isinstance(c, ast.Name)]
    return out


@functools.lru_cache(maxsize=None)
def _product_flow(rel: str) -> Flow:
    return Flow(product_trees()[rel])


def flow_of(trees: typing.Mapping[str, ast.Module], rel: str) -> Flow:
    """Разбор «откуда значения» файла `rel`; для дерева продукта — один на процесс прогона."""
    return _product_flow(rel) if _is_product(trees) else Flow(trees[rel])
