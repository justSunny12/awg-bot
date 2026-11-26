"""Мелкие разборы узлов: имя вызова, аргумент, строковый литерал, операторы уровня модуля."""
from __future__ import annotations

import ast
import typing


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""

def _arg(node: ast.Call, index: int, keyword: str) -> ast.expr | None:
    if len(node.args) > index:
        return node.args[index]
    return next((k.value for k in node.keywords if k.arg == keyword), None)


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value:
        return node.value
    return None

def _is_type_checking(test: ast.expr) -> bool:
    return ((isinstance(test, ast.Name) and test.id == "TYPE_CHECKING")
            or (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"))


def _import_time(body: list[ast.stmt]) -> typing.Iterator[ast.stmt]:
    """Операторы, исполняемые при импорте модуля: всё, кроме тел функций и
    ветки `if TYPE_CHECKING:`."""
    for st in body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield st
        if isinstance(st, ast.If):
            if not _is_type_checking(st.test):
                yield from _import_time(st.body)
            yield from _import_time(st.orelse)
        elif isinstance(st, (ast.Try, ast.TryStar)):
            yield from _import_time(st.body)
            for h in st.handlers:
                yield from _import_time(h.body)
            yield from _import_time(st.orelse)
            yield from _import_time(st.finalbody)
        elif isinstance(st, (ast.With, ast.For, ast.While, ast.ClassDef)):
            yield from _import_time(st.body)

def module_level(body: list[ast.stmt]) -> typing.Iterator[ast.stmt]:
    """Операторы уровня модуля: тело файла и ветки `if`/`try`/`with` в нём — без тел
    функций и классов."""
    for st in body:
        yield st
        if isinstance(st, ast.If):
            yield from module_level(st.body)
            yield from module_level(st.orelse)
        elif isinstance(st, (ast.Try, ast.TryStar)):
            for part in (st.body, *(h.body for h in st.handlers), st.orelse, st.finalbody):
                yield from module_level(part)
        elif isinstance(st, ast.With):
            yield from module_level(st.body)


def last_name(node: ast.expr) -> str:
    """Последнее имя цепочки: `db` у `db` и у `self.p.db`; у прочего — пустая строка."""
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
