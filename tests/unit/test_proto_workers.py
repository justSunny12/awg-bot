"""Потоки исполнителя (proto/workers.py): свой пул, доля каждого класса.

Цена ошибки: общий пул без долей — бот, занявший все потоки долгими вызовами,
и команда терминала, которая не дозывается до агента в аварии; очередь вместо
отказа — память исполнителя растёт от клиента, который шлёт быстрее, чем
читает; контекст, не дошедший до метода, — строка журнала без `req=`.
"""
import asyncio
import contextvars
import threading

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.workers import Workers

pytestmark = pytest.mark.unit

_mark: contextvars.ContextVar[str] = contextvars.ContextVar("test_workers_mark", default="")


@pytest.fixture
def gate():
    ev = threading.Event()
    yield ev
    ev.set()


async def test_call_over_the_share_is_busy_at_once(gate):
    """Сверх доли — сразу `busy`, без ожидания в очереди."""
    w = Workers({"bot": 2, "cli": 1})
    try:
        held = [asyncio.ensure_future(w.run("bot", gate.wait, 5)) for _ in range(2)]
        for _ in range(100):
            if w.busy("bot") == 2:
                break
            await asyncio.sleep(0.01)
        with pytest.raises(ApiError) as ei:
            await asyncio.wait_for(w.run("bot", lambda: 1), 0.5)
        assert ei.value.name == "busy" and ei.value.data.get("retry") is True
        gate.set()
        await asyncio.gather(*held)
        assert w.busy("bot") == 0
        assert await w.run("bot", lambda: 7) == 7, "доля не освободилась после конца вызовов"
    finally:
        gate.set()
        w.close()


async def test_busy_class_does_not_block_another(gate):
    """Бот занял всю свою долю — команда терминала исполняется сразу."""
    w = Workers({"bot": 3, "cli": 1})
    try:
        held = [asyncio.ensure_future(w.run("bot", gate.wait, 5)) for _ in range(3)]
        for _ in range(100):
            if w.busy("bot") == 3:
                break
            await asyncio.sleep(0.01)
        assert await asyncio.wait_for(w.run("cli", lambda: "ok"), 1) == "ok"
        gate.set()
        await asyncio.gather(*held)
    finally:
        gate.set()
        w.close()


async def test_context_variables_reach_the_method():
    w = Workers({"bot": 1})
    try:
        _mark.set("b17")
        assert await w.run("bot", _mark.get) == "b17"
    finally:
        w.close()


async def test_unknown_class_is_denied():
    w = Workers({"bot": 1})
    try:
        with pytest.raises(ApiError) as ei:
            await w.run("stranger", lambda: 1)
        assert ei.value.name == "denied"
    finally:
        w.close()


async def test_exception_in_the_method_frees_the_share():
    w = Workers({"bot": 1})

    def boom():
        raise RuntimeError("x")

    try:
        with pytest.raises(RuntimeError):
            await w.run("bot", boom)
        assert w.busy("bot") == 0
        assert await w.run("bot", lambda: 1) == 1
    finally:
        w.close()


@pytest.mark.parametrize("shares", [{}, {"bot": 0}, {"bot": 1, "cli": -1}])
def test_share_is_at_least_one(shares):
    with pytest.raises(ValueError):
        Workers(shares)
