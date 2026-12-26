"""Потоки исполнителя (proto/workers.py): свой пул, доля каждого класса.

Цена ошибки: общий пул без долей — бот, занявший все потоки долгими вызовами,
и команда терминала, которая не дозывается до агента в аварии; очередь вместо
отказа — память исполнителя растёт от клиента, который шлёт быстрее, чем
читает; контекст, не дошедший до метода, — строка журнала без `req=`.
"""
import asyncio
import contextvars
import threading
import time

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


async def _hold_all(w, cls, gate, n):
    held = [asyncio.ensure_future(w.run(cls, gate.wait, 5)) for _ in range(n)]
    for _ in range(200):
        if w.busy(cls) == n:
            break
        await asyncio.sleep(0.005)
    return held


async def test_burst_within_queue_passes_without_refusals():
    """Всплеск «доля + N» при `wait=1` проходит без отказов: ждущие получают место
    по мере освобождения."""
    w = Workers({"bot": 2}, queue=2)
    try:
        out = await asyncio.gather(*(w.run("bot", time.sleep, 0.05, wait=1.0) for _ in range(2 + 4)),
                                   return_exceptions=True)
        assert not [o for o in out if isinstance(o, BaseException)], out
        assert w.busy("bot") == 0
    finally:
        w.close()


async def test_queue_over_share_times_factor_is_busy_at_once(gate):
    w = Workers({"bot": 1}, queue=2)
    try:
        held = await _hold_all(w, "bot", gate, 1)
        waiting = [asyncio.ensure_future(w.run("bot", lambda: 1, wait=5)) for _ in range(2)]
        await asyncio.sleep(0.05)
        started = time.monotonic()
        with pytest.raises(ApiError) as ei:
            await w.run("bot", lambda: 1, wait=5)
        assert ei.value.name == "busy" and time.monotonic() - started < 0.5, "очередь сверх потолка ждёт"
        gate.set()
        assert await asyncio.gather(*waiting) == [1, 1]
        await asyncio.gather(*held)
    finally:
        gate.set()
        w.close()


async def test_wait_expires_as_busy(gate):
    w = Workers({"bot": 1})
    try:
        held = await _hold_all(w, "bot", gate, 1)
        started = time.monotonic()
        with pytest.raises(ApiError) as ei:
            await w.run("bot", lambda: 1, wait=0.2)
        assert ei.value.name == "busy" and 0.15 < time.monotonic() - started < 1.0
        gate.set()
        await asyncio.gather(*held)
    finally:
        gate.set()
        w.close()


async def test_share_returns_after_cancelling_waiters_before_start(gate):
    """300 отмен ожидающих до старта работы — доля не утекает: `busy` возвращается
    к нулю, новый вызов проходит."""
    w = Workers({"bot": 1}, queue=2)
    try:
        held = await _hold_all(w, "bot", gate, 1)
        for _ in range(150):
            t = [asyncio.ensure_future(w.run("bot", lambda: 1, wait=5)) for _ in range(2)]
            await asyncio.sleep(0)
            for x in t:
                x.cancel()
            await asyncio.gather(*t, return_exceptions=True)
        gate.set()
        await asyncio.gather(*held)
        for _ in range(100):
            if w.busy("bot") == 0:
                break
            await asyncio.sleep(0.01)
        assert w.busy("bot") == 0
        assert await asyncio.wait_for(w.run("bot", lambda: 5, wait=1), 2) == 5
    finally:
        gate.set()
        w.close()


async def test_cancelled_waiter_that_was_handed_the_slot_returns_it(gate):
    """Место отдали ждущему, а его тут же отменили — место возвращается."""
    w = Workers({"bot": 1}, queue=2)
    try:
        held = await _hold_all(w, "bot", gate, 1)
        waiter = asyncio.ensure_future(w.run("bot", lambda: 1, wait=5))
        await asyncio.sleep(0.05)
        gate.set()                                         # место освобождается: передача ждущему уже в очереди цикла…
        time.sleep(0.2)                                    # (цикл стоит — работа держателя успевает закончиться)
        asyncio.get_running_loop().call_soon(waiter.cancel)   # …а ждущего отменяют сразу после передачи, до того, как он его взял
        await asyncio.gather(waiter, return_exceptions=True)
        await asyncio.gather(*held)
        for _ in range(100):
            if w.busy("bot") == 0:
                break
            await asyncio.sleep(0.01)
        assert w.busy("bot") == 0
        assert await asyncio.wait_for(w.run("bot", lambda: 2, wait=1), 2) == 2
    finally:
        gate.set()
        w.close()


async def test_cancel_during_work_finishes_it_and_hands_result_to_discard(gate):
    """Отмена ожидающего начатую работу не прерывает: итог получает `discard`."""
    w = Workers({"bot": 1})
    got = []
    try:
        def work():
            gate.wait(5)
            return "итог"
        task = asyncio.ensure_future(w.run("bot", work, discard=got.append))
        for _ in range(100):
            if w.busy("bot") == 1:
                break
            await asyncio.sleep(0.005)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        gate.set()
        for _ in range(200):
            if got:
                break
            await asyncio.sleep(0.01)
        assert got == ["итог"]
        assert w.busy("bot") == 0
    finally:
        gate.set()
        w.close()
