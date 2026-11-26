"""Где объявлен класс, названный в файле, и форма файла одним проходом."""
from __future__ import annotations

import ast
import functools
import typing
from typing import Any, NamedTuple

from .lists import Place
from .paths import _is_product, _relative, product_trees
from .syntax import module_level


# ── где объявлен класс ──────────────────────────────────────────────────────
# Имя предка в `class X(Имя)` ничего не говорит о том, чей это класс: он приходит импортом
# (в том числе внутри функции), под псевдонимом (`as`, `Base = Имя`), цепочкой от модуля
# (`m.Имя`), перевозом через третий файл и через файл, который подменяет себя
# другим модулем (`sys.modules[__name__] = _same`). Разбор идёт по всем этим формам до файла
# с оператором `class`.

class ClassHome:
    """Файл и строка объявления класса, названного выражением в файле набора `trees`."""

    _DEPTH = 12

    def __init__(self, trees: typing.Mapping[str, ast.Module]) -> None:
        self.trees = trees
        self._names: dict[str, dict[str, tuple[Any, ...]]] = {}
        self._redirect: dict[str, str | None] = {}

    def _plain_file(self, module: str) -> str | None:
        base = module.replace(".", "/")
        return next((c for c in (f"{base}.py", f"{base}/__init__.py") if c in self.trees), None)

    def file_of(self, module: str, depth: int = 0) -> str | None:
        """Файл, который на деле отдаёт импорт `module`: сам модуль или тот, кем он (или
        его пакет) себя подменяет."""
        if depth > self._DEPTH or not module:
            return None
        rel = self._plain_file(module)
        if rel is not None:
            target = self.redirect(rel)
            return self.file_of(target, depth + 1) if target else rel
        head, _, tail = module.rpartition(".")
        parent = self._plain_file(head) if head else None
        target = self.redirect(parent) if parent else None
        return self.file_of(f"{target}.{tail}", depth + 1) if target else None

    def redirect(self, rel: str) -> str | None:
        """Модуль, которым файл подменяет себя (`sys.modules[__name__] = <импортированный модуль>`)."""
        if rel not in self._redirect:
            self._redirect[rel] = None
            names = self.names(rel)
            for st in module_level(self.trees[rel].body):
                if not isinstance(st, ast.Assign) or not isinstance(st.value, ast.Name):
                    continue
                for t in st.targets:
                    if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Name) and t.slice.id == "__name__"
                            and isinstance(t.value, ast.Attribute) and t.value.attr == "modules"):
                        b = names.get(st.value.id)
                        if b is not None and b[0] in ("module", "from"):
                            self._redirect[rel] = b[1] if b[0] == "module" else f"{b[1]}.{b[2]}"
        return self._redirect[rel]

    def names(self, rel: str) -> dict[str, tuple[Any, ...]]:
        """Имя в файле → `("class", файл, строка)`, `("from", модуль, имя)`, `("module", модуль)`
        или `("alias", выражение)`; импорты и классы — с любого уровня вложенности."""
        if rel in self._names:
            return self._names[rel]
        out: dict[str, tuple[Any, ...]] = {}
        tree = self.trees[rel]
        pkg = ".".join(rel.split("/")[:-1])
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                head = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
                for a in n.names:
                    out.setdefault(a.asname or a.name, ("from", head, a.name))
            elif isinstance(n, ast.Import):
                for a in n.names:
                    out.setdefault(a.asname or a.name.split(".")[0],
                                   ("module", a.name if a.asname else a.name.split(".")[0]))
        for n in ast.walk(tree):
            if isinstance(n, ast.ClassDef):
                out[n.name] = ("class", rel, n.lineno)
        for n in ast.walk(tree):
            if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                    and isinstance(n.value, (ast.Name, ast.Attribute)) and n.targets[0].id not in out):
                out[n.targets[0].id] = ("alias", n.value)
        self._names[rel] = out
        return out

    def of(self, rel: str, expr: ast.expr, depth: int = 0) -> Place | None:
        """Объявление класса, названного выражением `expr` в файле `rel` (`what` — имя класса)."""
        if depth > self._DEPTH:
            return None
        if isinstance(expr, ast.Subscript):                 # Generic[T]
            expr = expr.value
        if isinstance(expr, ast.Name):
            return self.of_name(rel, expr.id, depth)
        chain: list[str] = []
        cur = expr
        while isinstance(cur, ast.Attribute):
            chain.insert(0, cur.attr)
            cur = cur.value
        if not isinstance(cur, ast.Name) or not chain:
            return None
        b = self.names(rel).get(cur.id)
        if b is None or b[0] not in ("module", "from"):
            return None
        mod = b[1] if b[0] == "module" else f"{b[1]}.{b[2]}"
        while len(chain) > 1 and self.file_of(f"{mod}.{chain[0]}") is not None:
            mod = f"{mod}.{chain.pop(0)}"
        f = self.file_of(mod)
        return self.of_name(f, chain[0], depth + 1) if f is not None and len(chain) == 1 else None

    def of_name(self, rel: str, name: str, depth: int = 0) -> Place | None:
        b = self.names(rel).get(name)
        if b is None or depth > self._DEPTH:
            return None
        if b[0] == "class":
            return Place(b[1], b[2], name)
        if b[0] == "alias":
            return self.of(rel, b[1], depth + 1)
        if b[0] == "from":
            f = self.file_of(b[1])
            return self.of_name(f, b[2], depth + 1) if f is not None else None
        return None


@functools.lru_cache(maxsize=1)
def _product_classes() -> ClassHome:
    return ClassHome(product_trees())


def class_home(trees: typing.Mapping[str, ast.Module]) -> ClassHome:
    """Разбор объявлений классов набора `trees`; для дерева продукта — один на процесс прогона."""
    return _product_classes() if trees is product_trees() else ClassHome(trees)


# ── файл одним проходом ─────────────────────────────────────────────────────

class Shape(NamedTuple):
    """То, что сторожа ищут в файле чаще всего, — одним обходом дерева."""
    calls: list[ast.Call]
    froms: list[ast.ImportFrom]
    funcs: list[ast.FunctionDef | ast.AsyncFunctionDef]
    words: frozenset[str]             # имена атрибутов, импортированные имена и строки-имена


def _shape(tree: ast.Module) -> Shape:
    calls: list[ast.Call] = []
    froms: list[ast.ImportFrom] = []
    funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    words: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            calls.append(n)
        elif isinstance(n, ast.Attribute):
            words.add(n.attr)
        elif isinstance(n, ast.ImportFrom):
            froms.append(n)
            words.update(a.name for a in n.names)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append(n)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.isidentifier():
            words.add(n.value)
    return Shape(calls, froms, funcs, frozenset(words))


@functools.lru_cache(maxsize=None)
def _product_shape(rel: str) -> Shape:
    return _shape(product_trees()[rel])


def shape_of(trees: typing.Mapping[str, ast.Module], rel: str) -> Shape:
    """Вызовы, импорты `from`, функции и имена файла `rel`; для дерева продукта — один раз на процесс."""
    return _product_shape(rel) if _is_product(trees) else _shape(trees[rel])
