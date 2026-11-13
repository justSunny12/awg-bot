"""Шаги канала пары для действий модуля резерва агента (runtime/pairlink/steps.py, порт `pair_steps`).

- из потока исполнителя шаг идёт в цикле канала, поток получает его итог; подъём канала — с сервисами,
  на которых стоит порт;
- слово без ожидания ставится в цикл, и ответ не ждёт его отправки;
- отказ шага (исключение, срок) — шага нет, а не падение действия; из самого цикла ждать себя нельзя —
  шаг уходит задачей цикла; цикл закрыт — шага нет;
- первый подъём канала ставит порт сам, если старт процесса его не поставил.

Цена ошибки: действие агента ждёт цикл, который ждёт действие, — бот висит на нажатии; отказ канала
роняет удаление пары после того, как слово «gone» ушло.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from awgbot.runtime import pairlink
from awgbot.runtime.pairlink.steps import Steps

pytestmark = pytest.mark.unit


class Link:
    """Модуль канала: журнал шагов, слово «st» ждёт разрешения."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.release = asyncio.Event()

    async def ensure(self, services):
        self.calls.append(("ensure", services))

    async def send(self, kind, body=None):
        if kind == "st":
            await self.release.wait()
        self.calls.append(("send", kind))
        return kind != "lost"

    async def pair_accepted(self):
        self.calls.append(("accepted",))

    async def pair_wrong(self, left):
        self.calls.append(("wrong", left))

    async def pair_close(self, why, notify=False):
        if why == "boom":
            raise RuntimeError("сессия оборвалась")
        self.calls.append(("close", why, notify))

    def wake(self):
        self.calls.append(("wake",))

    async def shutdown(self):
        self.calls.append(("shutdown",))


async def test_steps_from_the_executor_thread_run_in_the_loop_and_return_their_outcome():
    link, svc = Link(), object()
    steps = Steps(link, svc, asyncio.get_running_loop())
    assert await asyncio.to_thread(steps.ensure) is True
    assert await asyncio.to_thread(lambda: steps.send("gone", None, wait=True)) is True
    assert await asyncio.to_thread(lambda: steps.send("lost", None, wait=True)) is False
    await asyncio.to_thread(steps.accepted)
    await asyncio.to_thread(steps.wrong, 2)
    await asyncio.to_thread(steps.close, "cancel", False)
    await asyncio.to_thread(steps.shutdown)
    assert link.calls == [("ensure", svc), ("send", "gone"), ("send", "lost"), ("accepted",), ("wrong", 2),
                          ("close", "cancel", False), ("shutdown",)]


async def test_a_word_without_waiting_is_queued_and_the_answer_does_not_wait_for_it():
    link = Link()
    steps = Steps(link, object(), asyncio.get_running_loop())
    assert await asyncio.to_thread(lambda: steps.send("st", {}, wait=False)) is True
    assert link.calls == [], "ответ дождался отправки"
    link.release.set()
    while not link.calls:
        await asyncio.sleep(0)
    assert link.calls == [("send", "st")]


async def test_a_failed_step_is_no_step_and_not_a_crash():
    link = Link()
    steps = Steps(link, object(), asyncio.get_running_loop())
    assert await asyncio.to_thread(steps.close, "boom", False) is None
    assert link.calls == []


async def test_from_the_loop_itself_the_step_is_a_task_and_nothing_waits():
    link = Link()
    steps = Steps(link, object(), asyncio.get_running_loop())
    assert steps.send("gone", None, wait=True) is False
    steps.wake()
    while len(link.calls) < 2:
        await asyncio.sleep(0)
    assert sorted(link.calls) == [("send", "gone"), ("wake",)]


def test_a_closed_loop_means_no_step():
    loop = asyncio.new_event_loop()
    loop.close()
    link = Link.__new__(Link)
    link.calls = []
    steps = Steps(link, object(), loop)
    assert steps.ensure() is False and steps.send("gone", None, wait=True) is False
    steps.wake()
    assert link.calls == []


async def test_the_first_raise_of_the_channel_attaches_the_port(monkeypatch):
    svc = types.SimpleNamespace(pair_steps=None, reserve_link_role=lambda: "")
    monkeypatch.setattr(pairlink, "_link", None)
    await pairlink.ensure(svc)
    assert isinstance(svc.pair_steps, Steps)
