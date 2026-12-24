"""Остановка агента и начатая работа: вызов службы хоста в полёте дорабатывает и получает ответ, новый вызов в окне
остановки — `unavailable{why: closing}`, спящие ожидания будятся сразу, выход ждёт только свои потоки и не дольше
предела, разрешение имён не оставляет потоков, которых ждал бы выход.

Цена ошибки: оборванный посреди вызов службы хоста оставляет запись агента и ответ клиенту ненаписанными; поток,
переживший остановку, держит процесс до SIGKILL по сроку юнита (обновление, откат, сторож висят).
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

import pytest

from awgbot.agent import main as agent_main, serve as agent_serve
from awgbot.agent.firewall import _net as fw_net
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.sched import Task
from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.peers.watch import Watcher
from awgbot.agent.slots import _net as slots_net
from awgbot.common.dnsauth import SystemNet
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Request

LIMIT_S = 5.0


class _Slow:
    """Модуль службы хоста, чей вызов идёт, пока тест его не отпустит."""

    def __init__(self) -> None:
        self.inside, self.go = threading.Event(), threading.Event()

    def conf(self) -> str:
        self.inside.set()
        assert self.go.wait(LIMIT_S)
        return "DUMMY-answer"


class _Listener:
    """Слушатель без соединений: дожидаться записи ответов не у кого."""

    async def settle(self, limit: float) -> None:
        return None


def _host(slow: _Slow) -> HostClient:
    return HostClient(lambda module, api, waiting: slow, lambda: None)


async def test_a_host_call_in_flight_is_awaited_by_the_stop_and_gets_its_answer():
    slow, halt, got = _Slow(), Halt(), []
    host = _host(slow)
    caller = threading.Thread(target=lambda: got.append(host.of("iface", object).conf()), daemon=True)  # type: ignore[attr-defined]
    caller.start()
    assert await asyncio.to_thread(slow.inside.wait, LIMIT_S)
    halt.set()
    drain = asyncio.ensure_future(agent_main._drain(halt, host.flight, _Listener()))
    await asyncio.sleep(0.05)
    assert not drain.done(), "остановка не дождалась вызова службы хоста в полёте"
    slow.go.set()
    await asyncio.wait_for(drain, LIMIT_S)
    await asyncio.to_thread(caller.join, LIMIT_S)
    assert got == ["DUMMY-answer"] and not host.flight.busy()


async def test_a_host_call_past_the_exit_limit_is_left_with_a_warning(monkeypatch, caplog):
    slow, halt = _Slow(), Halt()
    host = _host(slow)
    monkeypatch.setattr(agent_main, "EXIT_WORK_S", 0.2)
    monkeypatch.setattr(agent_main, "TAIL_S", 0.1)
    threading.Thread(target=lambda: host.of("iface", object).conf(), daemon=True).start()  # type: ignore[attr-defined]
    assert await asyncio.to_thread(slow.inside.wait, LIMIT_S)
    halt.set()
    with caplog.at_level(logging.WARNING, logger="awgbot.agent"):
        await asyncio.wait_for(agent_main._drain(halt, host.flight, _Listener()), LIMIT_S)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    slow.go.set()


def test_a_work_holds_the_stop_from_its_start_to_its_end_through_its_host_calls():
    slow = _Slow()
    slow.go.set()
    host = _host(slow)
    with host.flight.work():
        assert host.flight.busy() and not host.flight.settle(0.05), "работа до вызова службы хоста не держит остановку"
        host.of("iface", object).conf()  # type: ignore[attr-defined]
        assert host.flight.busy() and not host.flight.settle(0.05), "многошаговая работа отпущена между вызовами"
    assert host.flight.settle(0.05)


def test_after_the_stop_a_new_call_of_any_kind_is_closing_and_the_greeting_is_not():
    halt = Halt()
    inner = Dispatcher(classes=frozenset({"cli"}), primary=frozenset())
    wrapped: Any = agent_serve._Halting(inner, halt, HostClient(lambda *a: object(), lambda: None).flight)
    session = Session("cli")
    before, _ = wrapped.handle(session, Request("DUMMY.op", id=1))
    assert before.error is not None and before.error.data.get("why") != agent_serve.CLOSING
    halt.set()
    after, _ = wrapped.handle(session, Request("DUMMY.op", id=2))
    assert (after.error.name, after.error.data.get("why")) == ("unavailable", agent_serve.CLOSING)
    batch = wrapped.handle_batch(session, [Request("DUMMY.a", id=3), Request("DUMMY.b", id=4)])
    assert [(r.id, r.error.data.get("why")) for r in batch] == [(3, agent_serve.CLOSING), (4, agent_serve.CLOSING)]
    hello, _ = wrapped.handle(session, Request("hello", id=5))
    assert hello is None or hello.error is None or hello.error.data.get("why") != agent_serve.CLOSING
    assert wrapped.classes == inner.classes


def test_the_watcher_ends_on_the_stop_wake_not_on_its_wait():
    class _NoLanes:
        def served(self) -> list[Any]:
            return []
    watcher = Watcher(lanes=_NoLanes(), host=object(), sweeper=object(),  # type: ignore[arg-type]
                      store=object(), events=object())
    task, stop = Task("peers.watch", watcher.run, wake=watcher.poke), threading.Event()
    runner = threading.Thread(target=task.run, args=(stop,), daemon=True)
    runner.start()
    time.sleep(0.05)
    assert runner.is_alive(), "поток watcher упал до остановки"
    began = time.monotonic()
    stop.set()
    assert task.wake is not None
    task.wake()
    runner.join(LIMIT_S)
    assert not runner.is_alive() and time.monotonic() - began < 1.0


class _Exited(Exception):
    pass


def test_the_exit_leaves_a_stuck_thread_of_its_own_at_the_limit_and_ignores_threads_from_before(monkeypatch, caplog):
    def exit_(rc: int) -> None:
        raise _Exited(rc)
    monkeypatch.setattr(agent_main.os, "_exit", exit_)
    monkeypatch.setattr(agent_main, "EXIT_WORK_S", 0.2)
    old_release = threading.Event()
    old = threading.Thread(target=old_release.wait, name="DUMMY-before", daemon=False)
    old.start()
    try:
        before = frozenset(threading.enumerate())
        assert agent_main._leave(0, time.monotonic(), before) == 0, "выход ждал поток, что был до входа"
        release = threading.Event()
        stuck = threading.Thread(target=release.wait, name="DUMMY-stuck", daemon=False)
        stuck.start()
        try:
            with caplog.at_level(logging.WARNING, logger="awgbot.agent"), pytest.raises(_Exited) as e:
                agent_main._leave(3, time.monotonic(), before)
            assert e.value.args == (3,) and any("DUMMY-stuck" in r.getMessage() for r in caplog.records)
        finally:
            release.set()
            stuck.join(LIMIT_S)
    finally:
        old_release.set()
        old.join(LIMIT_S)


def test_a_real_name_resolution_leaves_no_thread_the_exit_would_wait_for():
    before = frozenset(threading.enumerate())
    for resolve in (fw_net.Dns().resolve, slots_net.Dns().resolve):
        try:
            resolve("localhost")
        except OSError:
            pass
    SystemNet().lookup("localhost", 3.0)
    assert agent_main.unfinished(0.2, before=before) == []
