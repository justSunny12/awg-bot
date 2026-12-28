"""Бот читает план завершения переезда (`migration.finish_plan`) только после «опросить сейчас» (`traffic.poll_now`) —
раньше в той же функции и отдельным оператором.

Цена ошибки: план называет тех, чьи устройства перестанут работать, по рукопожатиям последнего опроса, а сам его не
освежает — чтение чистое, свежесть — забота вызывающего. Бот, читающий план без опроса перед ним, показал бы
администратору список по отметкам прошлого такта: устройство, уже перешедшее на новый интерфейс, попало бы в
«перестанут работать», и наоборот. Опрос и план в одном операторе (`gather(...)`) идут разом — опрос не успевает
лечь под план, поэтому такой порядок тоже отвергается. Лямбда — своя функция: её тело исполняется позже.

Пока бот плана не читает, проверка дерева проходит без находок; честной её держит самопроверка на образцах:
правильные проходят, каждый неправильный — находка.
"""
from __future__ import annotations

import ast
import pathlib
from typing import Iterator

import pytest

from tests5.kit.arch import parsed

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]
BOT = ROOT / "awgbot" / "bot"

PLAN, POLL = "finish_plan", "poll_now"
# имя метода строкой — так бот зовёт агента мимо обёртки (`call("migration.finish_plan")`)
_METHODS = {PLAN: "migration.finish_plan", POLL: "traffic.poll_now"}
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _refers(node: ast.AST, name: str) -> bool:
    if isinstance(node, ast.Call):
        # чтение плана — вызов (`….finish_plan()` или `….finish_plan.call()`); имя метода как значение
        # (`Cb.finish_plan`, `finish_plan` голым именем) — не чтение
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "call":
            func = func.value
        if isinstance(func, ast.Attribute):
            return func.attr == name
        return name == POLL and isinstance(func, ast.Name) and func.id == name
    if isinstance(node, ast.Constant):
        return node.value == _METHODS[name]
    return False


def _own(scope: ast.AST) -> Iterator[tuple[ast.AST, ast.AST | None]]:
    """Узлы своей области, без вложенных функций, — с ближайшим объемлющим оператором (у лямбды его нет)."""
    if isinstance(scope, ast.Lambda):
        start: list[ast.AST] = [scope.body]
    else:
        start = list(getattr(scope, "body"))
    stack = [(n, n if isinstance(n, ast.stmt) else None) for n in start]
    while stack:
        node, stmt = stack.pop()
        yield node, stmt
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, _SCOPES):
                stack.append((child, child if isinstance(child, ast.stmt) else stmt))


def _at(node: ast.AST) -> tuple[int, int]:
    return getattr(node, "lineno", 0), getattr(node, "col_offset", 0)


def findings(text: str, name: str = "<образец>") -> list[str]:
    """Чтения плана без опроса перед ними — строками `файл:строка`."""
    tree = parsed(text)
    out: list[str] = []
    for scope in [tree, *(n for n in ast.walk(tree) if isinstance(n, _SCOPES))]:
        nodes = list(_own(scope))
        polls = [(n, s) for n, s in nodes if _refers(n, POLL)]
        for node, stmt in nodes:
            if not _refers(node, PLAN):
                continue
            # оператор опроса — другой; у лямбды операторов нет (`None is None`) — опрос в ней не засчитывается
            if not any(_at(p) < _at(node) and ps is not stmt for p, ps in polls):
                out.append(f"{name}:{_at(node)[0]}")
    return sorted(set(out))


def _files() -> list[pathlib.Path]:
    return sorted(BOT.rglob("*.py"))


_GOOD = {
    "await": """
async def show(traffic, migration):
    await traffic.poll_now()
    plan = await migration.finish_plan()
    return plan
""",
    "call_form": """
async def show(link):
    await link.traffic.poll_now.call()
    if True:
        plan = await link.migration.finish_plan.call()
    return plan
""",
    "method_name": """
def show(agent):
    agent.call("traffic.poll_now")
    return agent.call("migration.finish_plan")
""",
}

_GOOD["name_as_value"] = """
def keyboard(Cb, finish_plan):
    return [Btn(cb=Cb.finish_plan), Btn(cb=finish_plan)]
"""

_BAD = {
    "no_poll": """
async def show(migration):
    return await migration.finish_plan()
""",
    "poll_after": """
async def show(traffic, migration):
    plan = await migration.finish_plan()
    await traffic.poll_now()
    return plan
""",
    "poll_elsewhere": """
async def warm(traffic):
    await traffic.poll_now()

async def show(migration):
    return await migration.finish_plan()
""",
    "one_statement": """
async def show(traffic, migration):
    _, plan = await gather(traffic.poll_now(), migration.finish_plan())
    return plan
""",
    "lambda": """
def table(traffic, migration):
    traffic.poll_now()
    return {"plan": lambda: migration.finish_plan()}
""",
    "method_name_after": """
def show(agent):
    plan = agent.call("migration.finish_plan")
    agent.call("traffic.poll_now")
    return plan
""",
}


@pytest.mark.parametrize("case", sorted(_GOOD))
def test_the_guard_passes_a_poll_before_the_plan(case):
    assert findings(_GOOD[case]) == []


@pytest.mark.parametrize("case", sorted(_BAD))
def test_the_guard_flags_a_plan_without_a_poll_before_it(case):
    assert findings(_BAD[case]) != [], f"сторож пропустил образец {case}"


def test_the_guard_sees_the_bot():
    assert len(_files()) >= 50, f"сторож не видит кода бота: {BOT}"


def test_the_bot_polls_before_it_reads_the_finish_plan():
    bad = [f for p in _files() for f in findings(p.read_text(encoding="utf-8"), str(p.relative_to(ROOT)))]
    assert not bad, f"план завершения переезда читается без «опросить сейчас» перед ним: {bad}"
