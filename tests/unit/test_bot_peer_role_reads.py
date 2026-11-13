"""Роль администратора второго сервера над агентом только читает: обработчики экрана роли и окна
аварийного кода зовут у агента лишь чтения своего экрана и одну отметку «открыл бот».

Прежний сторож роли (tests/e2e/test_reserve_peer_admin.py) проверяет вызовы прежнего слоя в
peeradmin.py; обработчики, переведённые на агента, — здесь, по обращениям `agent.<модуль>.<операция>`.

Цена ошибки: новое действие в чате роли — человек другого сервера меняет данные этого.
"""
from __future__ import annotations

import ast
import inspect

import pytest

pytestmark = pytest.mark.unit

ALLOWED = {("reserve", "peer_admin"), ("reserve", "peer_admin_opened"), ("reserve", "code_prompt")}


def _ops_in(src: str) -> set[tuple[str, str]]:
    """(модуль, операция) каждого обращения `agent.<модуль>.<операция>` в исходнике."""
    out: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute)
                and isinstance(node.value.value, ast.Name) and node.value.value.id == "agent"):
            out.add((node.value.attr, node.attr))
    return out


def _agent_ops(module) -> set[tuple[str, str]]:
    return _ops_in(inspect.getsource(module))


def test_the_role_handlers_over_the_agent_read_only_their_screens():
    from awgbot.bot.handlers import peercodeask, peerscreen
    from awgbot.bot.screens import reserve as rs
    used = _agent_ops(peerscreen) | _agent_ops(peercodeask)
    assert used and used <= ALLOWED, f"роль зовёт у агента сверх своего экрана: {used - ALLOWED}"
    screens = {op for op in _agent_ops(rs) if op[1].startswith("peer_admin")}
    assert screens <= ALLOWED, screens


def test_the_guard_sees_a_planted_call():
    found = _ops_in("async def h(message, agent):\n    await agent.users.remove(1)\n")
    assert ("users", "remove") in found and not found <= ALLOWED
