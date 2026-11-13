"""Исполнитель действий резерва для операций агента (runtime/rsvport): операция зовёт его из своего
потока, а исполнитель кортежей и локальный канал к гостевому экземпляру живут на цикле процесса бота.

- кортежи действий идут на цикл исполнителя, и порт отвечает, только когда они исполнены;
- цикла нет (сборка без процесса бота) — действия идут своим циклом в отдельном потоке, и порт тоже
  ждёт их;
- позвали с самого цикла — ждать себя нельзя: действия задачей, ответ сразу;
- не дождались за срок — ответ «неизвестно» (для слова гостю — «не ушло»), действие дорабатывает само;
- слово гостю и просьба гостя идут на цикл, где поднят локальный канал (у гостевого экземпляра
  исполнитель кортежей сборкой не ставится); канала нет — «не ушло».

Цена ошибки: порт, ставящий корутину не на тот цикл, пишет в сокет пары или гостя чужим циклом —
обрыв или тишина; порт, не ждущий действий, — карточка после кнопки показывает прежнее состояние;
ожидание без срока или с самого цикла — бот замирает на нажатии.
"""
from __future__ import annotations

import asyncio
import threading
import types

import pytest

from awgbot.runtime import rsvactions, rsvport
from awgbot.runtime.pairlink import guestctl

pytestmark = pytest.mark.unit


@pytest.fixture()
def loop():
    """Цикл процесса бота в своём потоке."""
    lp = asyncio.new_event_loop()
    th = threading.Thread(target=lp.run_forever, daemon=True)
    th.start()
    yield lp, th
    lp.call_soon_threadsafe(lp.stop)
    th.join(5)
    lp.close()


def _recording(monkeypatch, seen: list):
    async def run(actions):
        await asyncio.sleep(0)
        seen.append((list(actions), threading.get_ident()))
    monkeypatch.setattr(rsvactions, "run", run)


def test_the_actions_go_to_the_loop_of_the_executor_and_the_port_waits(loop, monkeypatch):
    lp, th = loop
    monkeypatch.setattr(rsvactions, "_ctx", {"loop": lp})
    seen: list = []
    _recording(monkeypatch, seen)
    rsvport.Port().run([("send", "evict", {})])
    assert seen == [([("send", "evict", {})], th.ident)], "действия не на цикле исполнителя или порт не дождался"


def test_without_a_loop_the_actions_run_on_their_own_loop_and_the_port_waits(monkeypatch):
    monkeypatch.setattr(rsvactions, "_ctx", {})
    seen: list = []
    _recording(monkeypatch, seen)
    rsvport.Port().run([("live",)])
    assert [a for a, _t in seen] == [[("live",)]] and seen[0][1] != threading.get_ident()


def test_from_the_loop_itself_the_actions_go_as_a_task_without_waiting(loop, monkeypatch):
    lp, _th = loop
    monkeypatch.setattr(rsvactions, "_ctx", {"loop": lp})
    done = threading.Event()

    async def run(actions):
        done.set()
    monkeypatch.setattr(rsvactions, "run", run)

    async def press():
        rsvport.Port().run([("live",)])                     # с цикла: ответ сразу, без ожидания себя
        return done.is_set()
    assert asyncio.run_coroutine_threadsafe(press(), lp).result(5) is False
    assert done.wait(5), "действия с самого цикла потеряны"


def test_an_answer_that_did_not_come_in_time_is_unknown_and_the_action_finishes_itself(loop, monkeypatch):
    lp, _th = loop
    monkeypatch.setattr(rsvactions, "_ctx", {"loop": lp})
    monkeypatch.setattr(rsvport, "WAIT_S", 0.05)
    gate, finished = threading.Event(), threading.Event()

    class Srv:
        _server = types.SimpleNamespace(get_loop=lambda: lp)

        async def rearm(self, body):
            await asyncio.get_running_loop().run_in_executor(None, gate.wait)
            finished.set()
            return {"superseded": 0}
    monkeypatch.setattr(guestctl, "_server", Srv())
    assert rsvport.Port().rearm({"rearm": 1}) is None, "без ответа гостя — «не ушло»"
    gate.set()
    assert finished.wait(5), "слово гостю не доработало после срока ожидания"


def test_the_word_to_the_guest_goes_to_the_loop_of_the_local_channel(loop, monkeypatch):
    lp, th = loop
    monkeypatch.setattr(rsvactions, "_ctx", {})                # исполнитель кортежей не поднят
    where: list = []

    class Srv:
        _server = types.SimpleNamespace(get_loop=lambda: lp)

        def connected(self):
            return True

        async def rearm(self, body):
            where.append((dict(body), threading.get_ident()))
            return {"superseded": 3}
    monkeypatch.setattr(guestctl, "_server", Srv())
    port = rsvport.Port()
    assert port.guest_link() is True
    assert port.rearm({"rearm": 1}) == {"superseded": 3} and where == [({"rearm": 1}, th.ident)]


def test_the_guest_asks_on_the_loop_of_its_client(loop, monkeypatch):
    lp, th = loop
    monkeypatch.setattr(rsvactions, "_ctx", {})
    sent: list = []

    class Client:
        _task = types.SimpleNamespace(get_loop=lambda: lp)

        async def send(self, kind, body=None):
            sent.append((kind, threading.get_ident()))
            return True
    monkeypatch.setattr(guestctl, "_client", Client())
    assert rsvport.Port().back_req() is True and sent == [("back_req", th.ident)]


def test_without_the_local_channel_nothing_goes(monkeypatch):
    monkeypatch.setattr(guestctl, "_server", None)
    monkeypatch.setattr(guestctl, "_client", None)
    port = rsvport.Port()
    assert port.guest_link() is False and port.rearm({"rearm": 1}) is None and port.back_req() is False
