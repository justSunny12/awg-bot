"""Такт core (core/tick.py): сверка хоста с принятым состоянием по периоду.

Цена ошибки: такт, который встал после одного сбоя сверки, больше не
возвращает снесённую таблицу блокировок — заблокированные устройства ходят в
сеть до перезапуска core. Сверка в цикле событий держит сокет core на время
команды хоста: агент получает `timeout` на любой вызов. Такт, который не
слышит остановку, держит процесс до периода (минуту) после SIGTERM.
"""
import asyncio
import logging
import threading
import time

import pytest

from awgbot.core import tick
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit


async def _until(cond, deadline=5.0):
    """Ждать условия со сроком, а не паузой."""
    end = time.monotonic() + deadline
    while not cond():
        assert time.monotonic() < end, "условие не наступило в срок"
        await asyncio.sleep(0.005)


async def _finish(task, stop, deadline=2.0):
    stop.set()
    await asyncio.wait_for(task, deadline)


async def test_check_is_called_every_period():
    calls = []
    stop = asyncio.Event()
    task = asyncio.ensure_future(tick.run(lambda: calls.append(time.monotonic()), stop, period=0.01))
    await _until(lambda: len(calls) >= 3)
    await _finish(task, stop)
    assert len(calls) >= 3


async def test_check_runs_in_a_thread_and_the_loop_stays_alive():
    """Долгая сверка не держит цикл событий: пока она ждёт, цикл отпускает её."""
    loop_thread = threading.get_ident()
    entered, released = threading.Event(), threading.Event()
    seen = []

    def check():
        if seen:
            return
        seen.append(threading.get_ident())
        entered.set()
        seen.append(released.wait(2.0))            # отпустить её может только живой цикл

    stop = asyncio.Event()
    task = asyncio.ensure_future(tick.run(check, stop, period=0.01))
    await _until(entered.is_set)
    released.set()
    await _until(lambda: len(seen) == 2)
    await _finish(task, stop)
    assert seen[0] != loop_thread, "сверка шла в потоке цикла событий"
    assert seen[1] is True, "цикл событий стоял, пока шла сверка"


async def test_failing_check_does_not_stop_the_tick(caplog):
    calls = []

    def check():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("nft упал")

    stop = asyncio.Event()
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        task = asyncio.ensure_future(tick.run(check, stop, period=0.01))
        await _until(lambda: len(calls) >= 3)
        await _finish(task, stop)
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1, f"на один сбой — одна запись: {caplog.text}"
    assert errors[0].exc_info and errors[0].exc_info[0] is RuntimeError, "запись о сбое без трассы"


async def test_host_refusal_in_check_is_one_line_without_traceback(caplog):
    """Отказ хоста (программа не отработала) — ожидаемый исход: строка с именем
    отказа и его данными. Трасса раз в минуту о нём ничего не добавила бы."""
    calls = []

    def check():
        calls.append(1)
        if len(calls) == 1:
            raise ApiError("failed", {"cmd": "nft", "code": 1})

    stop = asyncio.Event()
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        task = asyncio.ensure_future(tick.run(check, stop, period=0.01))
        await _until(lambda: len(calls) >= 3)
        await _finish(task, stop)
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1, f"на один отказ — одна запись: {caplog.text}"
    assert errors[0].exc_info is None, "отказ хоста записан с трассой"
    assert "failed" in errors[0].getMessage() and "nft" in errors[0].getMessage(), errors[0].getMessage()


async def test_stop_interrupts_the_wait_at_once():
    calls = []
    stop = asyncio.Event()
    task = asyncio.ensure_future(tick.run(lambda: calls.append(1), stop, period=30.0))
    await asyncio.sleep(0.05)
    t0 = time.monotonic()
    await _finish(task, stop, deadline=1.0)
    assert time.monotonic() - t0 < 1.0
    assert calls == [], "сверка до первого периода"


async def test_no_calls_after_stop():
    calls = []
    stop = asyncio.Event()
    task = asyncio.ensure_future(tick.run(lambda: calls.append(1), stop, period=0.01))
    await _until(lambda: len(calls) >= 2)
    await _finish(task, stop)
    n = len(calls)
    await asyncio.sleep(0.1)
    assert len(calls) == n, "сверка после остановки"


async def test_stop_set_before_start_means_no_calls():
    calls = []
    stop = asyncio.Event()
    stop.set()
    await asyncio.wait_for(tick.run(lambda: calls.append(1), stop, period=0.001), 1.0)
    assert calls == []
