"""Сторож отказа `busy`: у агента и провода каждый `busy` называет свою причину ключом `why`.

В `awgbot/proto/**/*.py` и `awgbot/agent/**/*.py` каждый вызов `ApiError("busy", <данные>)` и
`RemoteError("busy", <данные>)` несёт данные литералом словаря `{…}` с ключом `"why"`. Данные не литералом
(имя, вызов, `dict(…)`, распаковка) — провал: статически не проверить — значит нельзя.

Цена ошибки: бот отличает повтор доставки обновления (`busy{why: running}` — молча) от прочей занятости
агента только по `why`; `busy` без причины бот показывает как «агент не отвечает», и если когда-то этим словом
снова назовут исполняющийся ключ, повтор доставки напугает человека отказом, а новый сбой без причины
разбирать будет нечем.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, parsed

ERRORS = frozenset({"ApiError", "RemoteError"})
RULE = "отказ busy — с данными литералом словаря и ключом \"why\""


def _name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _busy_calls(tree: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and _name(n) in ERRORS and n.args
            and isinstance(n.args[0], ast.Constant) and n.args[0].value == "busy"]


def _has_why(call: ast.Call) -> bool:
    data = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "data"), None)
    if not isinstance(data, ast.Dict) or None in data.keys:        # `{**x}` — чужие данные, причины не видно
        return False
    return any(isinstance(k, ast.Constant) and k.value == "why" for k in data.keys)


def bad_busy(src: str) -> list[str]:
    """«строка: исходник» каждого `busy` без `why` литералом."""
    return [f"{c.lineno}: {ast.unparse(c)}" for c in _busy_calls(parsed(src)) if not _has_why(c)]


def _files() -> list[Path]:
    return [p for part in ("proto", "agent") for p in sorted((PKG / part).rglob("*.py"))
            if "__pycache__" not in p.parts]


def test_every_busy_of_the_agent_and_the_wire_names_its_reason():
    bad = [f"{p.relative_to(ROOT).as_posix()}:{hit}" for p in _files()
           for hit in bad_busy(p.read_text(encoding="utf-8"))]
    assert not bad, f"{RULE}:\n" + "\n".join(bad)


@pytest.mark.parametrize("line, bad", [
    ('raise ApiError("busy", {"retry": True, "why": "running"})', False),
    ('raise RemoteError("busy", {"op": op, "why": "pool"}, via=v)', False),
    ('raise ApiError("busy", data={"why": JOB})', False),
    ('raise ApiError("busy", {"retry": True})', True),
    ('raise ApiError("busy")', True),
    ('raise ApiError("busy", data)', True),
    ('raise ApiError("busy", dict(why="running"))', True),
    ('raise ApiError("busy", {**data, "why": "running"})', True),
    ('raise RemoteError("busy", {"op": op}, via=v)', True),
    ('raise ApiError("conflict", {"retry": True})', False),           # не busy — не его правило
])
def test_the_guard_catches_a_busy_without_a_reason_and_spares_one_with_it(line, bad):
    assert bool(bad_busy(line + "\n")) is bad, (line, bad_busy(line + "\n"))


def test_the_scan_has_something_to_check():
    """Сторож не пуст: вызовы `busy` в обходе находятся (иначе он зелёный по пустоте)."""
    found = sum(len(_busy_calls(parsed(p.read_text(encoding="utf-8")))) for p in _files())
    assert found >= 3, f"обход видит {found} вызовов busy — сторож смотрит не туда"
