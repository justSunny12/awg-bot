"""Служебные имена данных обновления (бот, место показа) снимает каркас — реестр экранов (`screens.context`), а не
каждое место вызова: в пакете бота нет `….pop("bot")` / `….pop("place")` и сравнений с этими именами вне
`bot/screens.py`.

Цена ошибки: новое место вызова забывает снять имя — сборщик экрана падает «два значения одного имени» и человек
видит главную или внутреннюю ошибку вместо экрана; список служебных имён расходится по копиям.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator

from tests5.kit.arch import ROOT, parsed

BOT = ROOT / "awgbot" / "bot"
NAMES = frozenset({"bot", "place"})
OWNER = BOT / "screens.py"


def _named(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in NAMES
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(_named(e) for e in node.elts)
    return False


def found(tree: ast.Module, *, owner: bool) -> Iterator[int]:
    """Строки, где служебное имя снимается мимо каркаса."""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "pop"
                and node.args and _named(node.args[0])):
            yield node.lineno
        elif not owner and isinstance(node, ast.Compare) and any(_named(c) for c in node.comparators):
            yield node.lineno


def test_only_the_registry_strips_the_service_names():
    bad = [f"{path.relative_to(ROOT)}:{line}" for path in sorted(BOT.rglob("*.py"))
           for line in found(parsed(path.read_text(encoding="utf-8")), owner=path == OWNER)]
    assert bad == []


def test_the_guard_sees_a_pop_and_a_filter():
    """Сторож ловит оба способа: снятие из словаря и фильтр по имени."""
    src = 'data.pop("bot", None)\nctx = {k: v for k, v in d.items() if k not in ("bot", "place")}\n'
    assert list(found(ast.parse(src), owner=False)) == [1, 2]
    assert list(found(ast.parse(src), owner=True)) == [1]
