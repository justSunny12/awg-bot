"""Обработчик возвращает показу всё, что взял из данных обновления себе в подпись.

aiogram раздаёт данные обновления по именам: взятое в подпись (`link`, `clock`, `who`…) в `**data` уже не лежит. Показ
собирает экран-хозяин реестром, а сборщики требуют эти имена без умолчаний. Забытое имя не видно нигде: mypy молчит
(`**Any`), реестр отказ сборщика глушит строкой журнала — и человек видит главную вместо раздела или приглашение
закрытого ввода, которое не уходит.

Возврат бывает словом у вызова (`data, link=link`), словарём (`dict(data, link=link)`) и своим словарём (`**ctx`). Хозяин,
отданный готовым (`host`), реестром не собирается — ему имена не нужны.

Второй сторож того же — на ходу: `tests5/bot/conftest.py` роняет тест, в котором сборщик упал на недостающем имени. Он
видит цепочки через помощников, этот — места, которых не касается ни один тест.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from tests5.kit.arch import ROOT, parsed

BOT = ROOT / "awgbot" / "bot"
NAMES = frozenset({"link", "clock", "who", "role", "arrows", "gateways", "actor"})    # кладёт вход, берут сборщики
SHOWS = ("show.", "outcome.", "ongoing.", "screens.", "typed.", "common.lost", "common.opened", "common.no_profile",
         "common.refused")
HOST = {"show.over": 6, "show.over_typed": 6, "show.ask_over": 7, "typed.ask": 9}                       # место `host` среди позиционных


def _added(value: ast.expr, data: str) -> set[str] | None:
    """Имена, добавленные к данным обновления (`dict(data, link=link)`); выражение не о них — `None`."""
    if isinstance(value, ast.Name) and value.id == data:
        return set()
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict" and value.args \
            and isinstance(value.args[0], ast.Name) and value.args[0].id == data:
        return {k.arg for k in value.keywords if k.arg}
    return None


def _own(value: ast.expr) -> set[str] | None:
    """Имена своего словаря (`dict(link=link)`, `{"link": link}`); не узнать — `None`."""
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict" and not value.args:
        return {k.arg for k in value.keywords if k.arg}
    if isinstance(value, ast.Dict) and all(isinstance(k, ast.Constant) for k in value.keys):
        return {str(k.value) for k in value.keys if isinstance(k, ast.Constant)}
    return None


def _assigned(fn: ast.AsyncFunctionDef) -> Iterator[tuple[str, ast.expr]]:
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            to = node.targets[0]
            if isinstance(to, ast.Name):
                yield to.id, node.value
            elif isinstance(to, ast.Tuple) and isinstance(node.value, ast.Tuple):
                yield from ((t.id, v) for t, v in zip(to.elts, node.value.elts) if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            yield node.target.id, node.value


def _lost(fn: ast.AsyncFunctionDef) -> Iterator[tuple[int, str, list[str]]]:
    """Вызовы показа, которым данные обновления отданы без взятых имён: строка, вызов, чего нет."""
    if fn.args.kwarg is None:
        return
    data = fn.args.kwarg.arg
    taken = {a.arg for a in (*fn.args.args, *fn.args.kwonlyargs)} & NAMES
    based: dict[str, set[str]] = {data: set()}             # словари поверх данных обновления → что в них вернули
    own: dict[str, set[str] | None] = {}
    for name, value in _assigned(fn):
        got = _added(value, data)
        if got is not None:
            based.setdefault(name, set()).update(got)
        else:
            own[name] = _own(value)
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call) or not (name := ast.unparse(node.func)).startswith(SHOWS):
            continue
        have = {k.arg for k in node.keywords if k.arg}
        if "host" in have or len(node.args) > HOST.get(name, 99):
            continue
        whole = blind = False
        for value in (*node.args, *(k.value for k in node.keywords if k.arg is None)):
            added = based.get(value.id) if isinstance(value, ast.Name) else _added(value, data)
            if added is not None:
                whole, have = True, have | added
        for k in node.keywords:
            if k.arg is None and not (isinstance(k.value, ast.Name) and k.value.id in based):
                mine = own.get(k.value.id) if isinstance(k.value, ast.Name) else None
                blind, have = blind or mine is None, have | (mine or set())
        if whole and not blind and taken - have:
            yield node.lineno, name, sorted(taken - have)


def _handlers(tree: ast.Module) -> Iterator[ast.AsyncFunctionDef]:
    yield from (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef))


def test_a_handler_gives_the_show_every_name_it_took():
    lost = [f"{p.relative_to(ROOT)}:{line} {fn.name}: {call} без {', '.join(names)}"
            for p in sorted(BOT.rglob("*.py")) for fn in _handlers(parsed(Path(p).read_text(encoding="utf-8")))
            for line, call, names in _lost(fn)]
    assert not lost, "показ не получит взятого обработчиком:\n" + "\n".join(lost)


SAMPLE = '''
async def bare(cb, db, link, clock, **data):
    await show.close_input(cb.bot, db, place, state, data)
async def half(cb, db, link, clock, **data):
    await outcome.done_here(cb, db, target, data, link=link)
async def spread(message, db, link, **ctx):
    await show.back_to_context(message, db, memo, **ctx)
async def word(cb, db, link, **data):
    await outcome.done_here(cb, db, target, data, link=link)
async def packed(cb, db, link, clock, **data):
    await show.close_input(cb.bot, db, place, state, dict(data, link=link, clock=clock))
async def renamed(message, db, link, **ctx):
    ctx = dict(ctx, link=link)
    await show.back_to_context(message, db, memo, **ctx)
async def own(cb, db, link, **data):
    extra = dict(state=state, link=link)
    await outcome.done_here(cb, db, target, data, **extra)
async def ready(cb, db, link, **data):
    await show.over(cb, db, kind, 0, layer, data, host)
async def nothing(cb, db, **data):
    await outcome.done_here(cb, db, target, data)
'''


def test_the_guard_sees_the_loss_and_every_way_of_giving_back():
    found = {fn.name: [names for _, _, names in _lost(fn)] for fn in _handlers(ast.parse(SAMPLE))}
    assert {k: v for k, v in found.items() if v} == {"bare": [["clock", "link"]], "half": [["clock"]], "spread": [["link"]]}
