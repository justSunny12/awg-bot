"""Исполнитель канала Telegram (runtime/tgexec): мост «нить → цикл событий» под
синхронным договором модуля канала.

Цена ошибки: синхронный вызов с нити цикла — цикл ждёт сам себя, бот нем до срока моста;
мост без срока — нить пула висит вечно, такты встают; запрос, брошенный по сроку и не
снятый, — deleteWebhook проходит после «не ответил», и такт повторяет его поверх; запись
состояния изнутри корутины моста — при пуле в одну нить (одно ядро) она ждёт нить, занятую
самим вызовом, и взятие канала каждый раз кончается сроком.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
import types

import pytest

from awgbot.runtime import pollctl, rsvactions, tgexec

pytestmark = pytest.mark.integration


class _Bot:
    def __init__(self):
        self.deleted = 0

    async def delete_webhook(self, drop_pending_updates=True):
        assert drop_pending_updates is False, "очередь сообщений сброшена"
        self.deleted += 1
        return True

    async def get_webhook_info(self):
        return types.SimpleNamespace(url="", pending_update_count=0, last_error_date=None, last_error_message=None)


def _svc(seen: dict):
    def plan(kind):
        seen["plan"] = threading.get_ident()
        return {"epoch": 4, "forced": False, "step": kind, "tell_at": 100}

    def mine(state, **kw):
        seen["mine"] = threading.get_ident()

    def mark():
        seen["mark"] = True
        return []
    return types.SimpleNamespace(reserve_tg_take_plan=plan, reserve_set_poll=mine, reserve_tg_taken_mark=mark,
                                 reserve_paired=lambda: False)


async def test_a_synchronous_call_from_the_loop_thread_is_refused_at_once():
    bridge = tgexec.Bridge(_Bot(), None, asyncio.get_running_loop())
    for call in (bridge.webhook_info, bridge.delete_webhook, bridge.poll_start, bridge.poll_stop):
        with pytest.raises(RuntimeError):
            call()


async def test_an_unanswered_request_ends_as_not_answered_and_is_withdrawn(monkeypatch):
    monkeypatch.setattr(tgexec, "BRIDGE_S", 0.2)
    gone = asyncio.Event()
    started = threading.Event()

    class _Pc:
        async def unhook(self):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                gone.set()
                raise
    bridge = tgexec.Bridge(_Bot(), _Pc(), asyncio.get_running_loop())
    assert await asyncio.to_thread(bridge.delete_webhook) is False
    assert started.is_set()
    await asyncio.wait_for(gone.wait(), 5)


def test_without_a_running_loop_the_executor_has_not_answered():
    loop = asyncio.new_event_loop()
    loop.close()
    for bridge in (tgexec.Bridge(_Bot(), None, None), tgexec.Bridge(_Bot(), object(), loop)):
        assert bridge.webhook_info() is None and bridge.delete_webhook() is False
    assert tgexec.Bridge(_Bot(), object(), loop).poll_stop() is False
    assert tgexec.Bridge(_Bot(), None, None).poll_stop() is True, "без поллинга передача идёт дальше, как прежде"


def test_the_deadline_covers_the_longest_bot_api_request():
    from awgbot.runtime import tgsession
    longest = (tgsession.ATTEMPTS - 1) * (tgsession.CONNECT_S + tgsession.RETRY_PAUSE_S) + tgsession.TOTAL_S
    assert tgexec.REQUEST_MAX_S == longest and longest < tgexec.BRIDGE_S < 60


async def test_a_take_needs_one_worker_thread_and_writes_the_word_in_it(monkeypatch):
    loop = asyncio.get_running_loop()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    loop.set_default_executor(pool)
    seen: dict = {}
    bot, svc = _Bot(), _svc(seen)
    pc = pollctl.PollControl(None, bot, svc)
    box: dict = {}
    monkeypatch.setattr(rsvactions, "_ctx", box)
    rsvactions.setup(bot, svc, pc)
    started = time.monotonic()
    await asyncio.wait_for(rsvactions.run([("take_tg",)]), 10)
    assert bot.deleted == 1 and seen.get("mark") is True, seen
    assert seen["mine"] == seen["plan"], "слово «отвечаю я» записано не в нити вызова"
    assert pc._wake.is_set(), "поллинг не пущен после взятия"
    assert time.monotonic() - started < tgexec.BRIDGE_S / 2, "взятие ждало срок моста"


async def test_a_batch_that_is_not_confirmed_is_a_failed_hand_over():
    class _Silent(_Bot):
        async def get_updates(self, **kw):
            raise RuntimeError("Telegram не ответил")
    bot = _Silent()
    pc = pollctl.PollControl(None, bot, types.SimpleNamespace())
    chan = tgexec.channel(tgexec.Bridge(bot, pc, asyncio.get_running_loop()), types.SimpleNamespace())
    assert (await asyncio.to_thread(chan.hand, 3)).state == "failed"


def test_the_answer_of_telegram_in_the_words_of_the_port():
    ts = 1_700_000_000
    info = tgexec.hook_info({"url": "https://203.0.113.9:8443/DUMMY", "pending_update_count": 3, "last_error_date": ts,
                             "last_error_message": "Connection timed out"})
    from datetime import datetime
    assert info.url and info.pending == 3 and info.error == "Connection timed out"
    assert datetime.fromisoformat(info.error_at).timestamp() == ts
    assert tgexec.hook_info({"url": "", "pending_update_count": 0, "last_error_date": 0}).error_at is None
    assert tgexec.hook_info(None) is None


def test_the_port_methods_this_release_does_not_use_refuse_loudly():
    bridge = tgexec.Bridge(_Bot(), None, None)
    with pytest.raises(NotImplementedError):
        bridge.release()
    with pytest.raises(NotImplementedError):
        bridge.set_webhook(8443, "DUMMY")


def test_telling_the_guest_goes_through_the_module_and_a_refusal_goes_up(monkeypatch):
    from awgbot.infra import rsvzone
    put = []
    monkeypatch.setattr(rsvzone, "guest_put", lambda name, data: put.append((name, data)))
    svc = types.SimpleNamespace()
    assert tgexec.prepare(svc).state == "ready" and put == [("tg_take", "1")]

    def boom(name, data):
        raise OSError("закладка не легла")
    monkeypatch.setattr(rsvzone, "guest_put", boom)
    with pytest.raises(OSError):
        tgexec.prepare(svc)
