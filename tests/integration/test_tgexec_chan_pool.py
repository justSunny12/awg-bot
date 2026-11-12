"""Операции канала Telegram (runtime/rsvactions) — в своих нитях, а не в общем пуле цикла.

Корутине исполнителя канала (мост к боту) общий пул нитей цикла нужен самой: сессия
Bot API разрешает имя сервера распознавателем aiohttp, а тот зовёт `getaddrinfo` в этом
пуле. Здесь общий пул — одна нить, а корутина моста на каждом шаге обращается к нему.

- взять канал (снять вебхук, слово «отвечаю я», опрос), спросить, чей он (такт и
  рычаг меню), передать бота — проходят сразу, а не по сроку моста;
- слово «отвечаю я» записано в нити операции, как прежде;
- контекст вызывающего (переменные контекста) доходит до нити операции, как у
  `asyncio.to_thread`.

Цена ошибки: при одном ядре (или занятом пуле) каждое взятие канала ждёт срок моста
впустую и кончается «не ответил» — возврат пользователей с резерва стоит, deleteWebhook
повторяется поверх.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import threading
import time
import types

import pytest

from awgbot.runtime import rsvactions, tgexec

pytestmark = pytest.mark.integration

_WHO: contextvars.ContextVar[str] = contextvars.ContextVar("who", default="")


async def _shared_pool() -> bool:
    """То, что делает распознаватель имён сессии Bot API: шаг в общем пуле цикла."""
    return await asyncio.get_running_loop().run_in_executor(None, lambda: True)


class _Bot:
    async def get_webhook_info(self):
        await _shared_pool()
        return types.SimpleNamespace(url="", pending_update_count=0, last_error_date=None, last_error_message=None)


class _Pc:
    """Управление опросом: каждая корутина моста ходит в общий пул."""

    def __init__(self):
        self.resumed = 0

    async def unhook(self):
        return await _shared_pool()

    def resume(self):
        self.resumed += 1

    async def release(self):
        return await _shared_pool()

    def wake(self):
        pass


def _svc(seen: dict):
    def plan(kind):
        seen["plan"] = threading.get_ident()
        seen["who"] = _WHO.get()
        return {"epoch": 4, "forced": False, "step": kind, "tell_at": 100}

    def mine(state, **kw):
        seen["mine"] = threading.get_ident()

    def mark():
        seen["mark"] = True
        return []
    return types.SimpleNamespace(reserve_tg_take_plan=plan, reserve_set_poll=mine, reserve_tg_taken_mark=mark,
                                 reserve_paired=lambda: False)


@pytest.fixture()
def one_thread(monkeypatch):
    """Срок моста короткий (не прошедшая операция видна сразу), контекст исполнителя — свой;
    общий пул в одну нить ставит сам тест — на своём цикле."""
    monkeypatch.setattr(tgexec, "BRIDGE_S", 5.0)
    monkeypatch.setattr(rsvactions, "_ctx", {})


def _one_thread_pool() -> asyncio.AbstractEventLoop:
    loop = asyncio.get_running_loop()
    loop.set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=1))
    return loop


async def test_a_take_passes_when_the_bridge_needs_the_shared_pool(one_thread):
    seen: dict = {}
    bot, pc, svc = _Bot(), _Pc(), _svc(seen)
    loop = _one_thread_pool()
    rsvactions.setup(bot, svc, tg=tgexec.Bridge(bot, pc, loop))
    _WHO.set("такт")
    started = time.monotonic()
    got = await asyncio.wait_for(rsvactions.take("take_tg"), 10)
    assert got is not None and got[0].state == "taken", got
    assert time.monotonic() - started < tgexec.BRIDGE_S / 2, "взятие ждало срок моста"
    assert seen["mine"] == seen["plan"] != threading.main_thread().ident, "слово записано не в нити операции"
    assert seen["who"] == "такт", "контекст вызывающего не дошёл до нити операции"
    assert pc.resumed == 1


async def test_whose_channel_and_the_hand_over_pass_too(one_thread):
    seen: dict = {}
    bot, pc, svc = _Bot(), _Pc(), _svc(seen)
    loop = _one_thread_pool()
    rsvactions.setup(bot, svc, tg=tgexec.Bridge(bot, pc, loop))
    started = time.monotonic()
    assert await asyncio.wait_for(rsvactions.check("такт"), 10) is not None
    assert await asyncio.wait_for(rsvactions.check_by(bot, "рычаг"), 10) is not None
    handed = await asyncio.wait_for(rsvactions._in_chan_pool(rsvactions._hand_now, rsvactions._chan(),
                                                              types.SimpleNamespace(reserve_tg_epoch=lambda: 4)), 10)
    assert handed.state == "handed"
    assert time.monotonic() - started < tgexec.BRIDGE_S, "операция ждала срок моста"


async def test_the_operations_of_the_channel_run_off_the_shared_pool(one_thread):
    loop = _one_thread_pool()
    shared: set = set()
    await loop.run_in_executor(None, lambda: shared.add(threading.get_ident()))
    own = await rsvactions._in_chan_pool(threading.get_ident)
    assert own not in shared, "операция канала — в общем пуле цикла"
    assert rsvactions.CHAN_THREADS <= 2
