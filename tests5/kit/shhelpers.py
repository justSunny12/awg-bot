"""shhelpers.py — помощники службы хоста, через параметр которых режим доходит до скрипта.

Модуль службы хоста редко пишет режим прямо в список вызова скрипта: чаще метод-помощник
(`self._run(link, "--stage", …)`, `ZoneScript.ran("--take", …)`) кладёт свой параметр в
список аргументов, а режим стоит литералом у вызывающего. Здесь — какие параметры каких
помощников уходят в список вызова (по определению помощника: параметр стоит в списке на
месте режима, сам или распакованным `*args`), и где такие помощники зовут — в своём классе,
функцией модуля или методом класса, импортированного из другого модуля службы хоста. Что
делать с аргументом на месте параметра — `shiface.core_uses`.
"""
from __future__ import annotations

import ast
import functools
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Union

Func = Union[ast.FunctionDef, ast.AsyncFunctionDef]
Refs = dict[str, str]


@dataclass(frozen=True)
class Param:
    script: str           # ключ скрипта, в чей список вызова уходит параметр
    name: str
    index: int | None     # место среди позиционных аргументов вызова (без self); None — только по имени
    starred: bool         # параметр — список, распакованный в список вызова (`[path, *args]`)


@dataclass
class Helpers:
    params: dict[int, set[Param]] = field(default_factory=dict)    # id(функции) → её параметры-режимы
    sites: dict[int, list[tuple[ast.Call, Param]]] = field(default_factory=dict)   # id(функции) → вызовы помощников


def names_in(node: ast.AST, refs: Refs) -> set[str]:
    return {refs[n.id] for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in refs}


def local_refs(f: Func, refs: Refs) -> dict[str, set[str]]:
    """Локальные имена, которым присвоен путь скрипта (`script = self.path(X)`); список — не путь."""
    out: dict[str, set[str]] = {}
    for n in ast.walk(f):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            got = names_in(n.value, refs)
            if got and not isinstance(n.value, ast.List):
                out[n.targets[0].id] = got
    return out


def script_lists(f: Func, refs: Refs) -> Iterator[tuple[str, list[ast.expr]]]:
    """Списки вызова скрипта в функции и их хвост после пути: список, начатый путём скрипта,
    и список без пути, отданный вызову рядом с именем скрипта (`run(host, dir, X, [mode], env)`)."""
    local = local_refs(f, refs)

    def head_of(e: ast.expr) -> set[str]:
        return names_in(e, refs) or (local.get(e.id, set()) if isinstance(e, ast.Name) else set())

    for n in ast.walk(f):
        if isinstance(n, ast.List) and n.elts:
            head = head_of(n.elts[0])
            if len(head) == 1:
                yield next(iter(head)), n.elts[1:]
        elif isinstance(n, ast.Call):
            for a in n.args:
                if isinstance(a, ast.List) and a.elts and not head_of(a.elts[0]):
                    near: set[str] = set()
                    for b in n.args:
                        if b is not a:
                            near |= head_of(b)
                    if len(near) == 1:
                        yield next(iter(near)), a.elts


def _slots(rest: list[ast.expr], style: str) -> list[ast.expr]:
    # где в хвосте стоит режим: у `word` — первым словом, у `dash` — где угодно, у `none` режимов нет
    return rest[:1] if style == "word" else list(rest) if style == "dash" else []


def _is_method(f: Func, in_class: bool) -> bool:
    return in_class and not any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in f.decorator_list)


def _param(f: Func, name: str, script: str, starred: bool, method: bool) -> Param | None:
    pos = [a.arg for a in f.args.posonlyargs + f.args.args]
    if method and pos:
        pos = pos[1:]
    if name in pos:
        return Param(script, name, pos.index(name), starred)
    if name in (a.arg for a in f.args.kwonlyargs):
        return Param(script, name, None, starred)
    return None


def arg_of(call: ast.Call, p: Param) -> ast.expr | None:
    """Выражение на месте параметра `p` в вызове; нет (взято умолчание) — None."""
    if p.index is not None and p.index < len(call.args) and not any(
            isinstance(a, ast.Starred) for a in call.args[:p.index + 1]):
        return call.args[p.index]
    return next((k.value for k in call.keywords if k.arg == p.name), None)


def _self_call(call: ast.Call) -> str | None:
    fn = call.func
    if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "self":
        return fn.attr
    return None


def _group_helpers(funcs: list[Func], refs: Refs, styles: Refs, in_class: bool) -> dict[str, set[Param]]:
    """Помощники группы (методы класса или функции модуля): имя → параметры-режимы. Параметр,
    который помощник передаёт дальше на место параметра-режима другого помощника той же
    группы (`ran(mode)` → `self.done(mode)`), — тоже режим."""
    out: dict[str, set[Param]] = {f.name: set() for f in funcs}
    for f in funcs:
        for script, rest in script_lists(f, refs):
            for e in _slots(rest, styles.get(script, "none")):
                starred = isinstance(e, ast.Starred)
                v = e.value if isinstance(e, ast.Starred) else e
                if isinstance(v, ast.Name):
                    p = _param(f, v.id, script, starred, _is_method(f, in_class))
                    if p is not None:
                        out[f.name].add(p)
    changed = True
    while changed:
        changed = False
        for f in funcs:
            for call in (n for n in ast.walk(f) if isinstance(n, ast.Call)):
                callee = _self_call(call) if in_class else (call.func.id if isinstance(call.func, ast.Name) else None)
                for p in list(out.get(callee or "", ())):
                    a = arg_of(call, p)
                    if isinstance(a, ast.Name):
                        q = _param(f, a.id, p.script, p.starred, _is_method(f, in_class))
                        if q is not None and q not in out[f.name]:
                            out[f.name].add(q)
                            changed = True
    return {k: v for k, v in out.items() if v}


def _defs(body: list[ast.stmt]) -> list[Func]:
    return [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


@functools.lru_cache(maxsize=None)
def _tree(path: str) -> ast.Module:
    return ast.parse(Path(path).read_text(encoding="utf-8"))


def _imported_helpers(imported: dict[str, tuple[str, str]], root: Path, styles: Refs,
                      refs_of: Callable[[Path], Refs]) -> dict[str, dict[str, set[Param]]]:
    """Классы, импортированные из модулей под `root`, у которых есть помощники: имя у
    импортирующего → метод → параметры-режимы."""
    out: dict[str, dict[str, set[Param]]] = {}
    for local, (mod, orig) in imported.items():
        try:
            spec = importlib.util.find_spec(mod)
        except (ImportError, ValueError):
            continue
        origin = spec.origin if spec else None
        if not origin or not origin.endswith(".py") or not Path(origin).is_relative_to(root):
            continue
        cls = next((n for n in _tree(origin).body if isinstance(n, ast.ClassDef) and n.name == orig), None)
        if cls is None:
            continue
        got = _group_helpers(_defs(cls.body), refs_of(Path(origin)), styles, True)
        if got:
            out[local] = got
    return out


def _annotated_as(f: Func, classes: set[str]) -> dict[str, str]:
    args = f.args.posonlyargs + f.args.args + f.args.kwonlyargs
    return {a.arg: a.annotation.id for a in args if isinstance(a.annotation, ast.Name) and a.annotation.id in classes}


def scan(tree: ast.Module, refs: Refs, styles: Refs, imported: dict[str, tuple[str, str]], root: Path,
         refs_of: Callable[[Path], Refs]) -> Helpers:
    """Параметры-режимы функций модуля и вызовы помощников в них: своих (`self.m(…)`,
    `f(…)`) и методов импортированного класса через параметр с его аннотацией или атрибут,
    которому такой параметр присвоен (`self._script = script`)."""
    groups: list[tuple[list[Func], bool]] = [(_defs(tree.body), False)]
    groups += [(_defs(n.body), True) for n in tree.body if isinstance(n, ast.ClassDef)]
    module_h = _group_helpers(groups[0][0], refs, styles, False)
    foreign = _imported_helpers(imported, root, styles, refs_of)
    attrs: dict[str, str] = {}
    for funcs, _ in groups:
        for f in funcs:
            typed = _annotated_as(f, set(foreign))
            for n in ast.walk(f):
                target = n.targets[0] if isinstance(n, ast.Assign) and len(n.targets) == 1 else \
                    n.target if isinstance(n, ast.AnnAssign) else None
                value = n.value if isinstance(n, (ast.Assign, ast.AnnAssign)) else None
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"
                        and isinstance(value, ast.Name) and value.id in typed):
                    attrs[target.attr] = typed[value.id]
    out = Helpers()
    for funcs, in_class in groups:
        own_h = _group_helpers(funcs, refs, styles, in_class) if in_class else module_h
        for f in funcs:
            out.params[id(f)] = own_h.get(f.name, set())
            typed = _annotated_as(f, set(foreign))
            sites: list[tuple[ast.Call, Param]] = []
            for call in (n for n in ast.walk(f) if isinstance(n, ast.Call)):
                fn = call.func
                found: set[Param] = set()
                mine = _self_call(call) if in_class else None
                if mine is not None and mine in own_h:
                    found = own_h[mine]
                elif isinstance(fn, ast.Name) and fn.id in module_h:
                    found = module_h[fn.id]
                elif isinstance(fn, ast.Attribute):
                    recv = fn.value
                    cls = typed.get(recv.id) if isinstance(recv, ast.Name) else \
                        attrs.get(recv.attr) if isinstance(recv, ast.Attribute) and isinstance(recv.value, ast.Name) \
                        and recv.value.id == "self" else None
                    found = foreign.get(cls or "", {}).get(fn.attr, set())
                sites += [(call, p) for p in sorted(found, key=lambda p: (p.script, p.name))]
            out.sites[id(f)] = sites
    return out
