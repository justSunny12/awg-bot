"""Остановка процесса агента целиком (`main.serve`, `main.main`): вызов службы хоста в полёте по сигналу дорабатывает
и отвечает клиенту, выход — в пределе; остановка (`Halt`) ставится первой — до остановки планировщика — и на отказе
после подъёма сокета; выход процесса ждёт свои потоки и на отказе входа.

Служба хоста — как в `test_main_start` (вход её дождался), кроме модуля `unit`: его включение бота идёт, пока тест
его не отпустит. Терминал на сокете агента — подменой класса соединения (`classify`): тест идёт не от root.

Цена ошибки: вызов, оборванный посреди работы службы хоста, оставляет терминал без ответа, а запись агента —
ненаписанной; остановка, поставленная после планировщика или не поставленная на отказе, держит ждущие вызовы до их
срока; выход без ожидания своих потоков на отказе входа — потоки обрываются интерпретатором либо держат процесс до
SIGKILL.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any

import pytest

from awgbot.agent import main, serve as agent_serve
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.local import connect_unix
from awgbot.proto.transport.peer import Peer
from tests5.process._agent import Journal, conf_of, host_reached
from tests5.process.test_main_life import _cores
from tests5.process.test_main_start import _up
from tests5.roles._make import LIMIT_S, Down

OTHER = os.getuid() + 1


class _Unit:
    """Модуль `unit` службы хоста: включение бота по лежащему файлу идёт, пока тест его не отпустит; итог —
    «ждать нечего»; прочее — как у службы хоста с лежащим сокетом."""

    def __init__(self) -> None:
        self.inside, self.go = threading.Event(), threading.Event()

    def adapter_on(self, adapter: str) -> None:
        self.inside.set()
        self.go.wait(4 * LIMIT_S)

    def adapter_settle(self, adapter: str, accepted: bool) -> str:
        return "idle"

    def __getattr__(self, name: str) -> Any:
        return getattr(Down("unit"), name)


def _held(monkeypatch: pytest.MonkeyPatch, journal: Journal) -> _Unit:
    unit = _Unit()
    monkeypatch.setattr(main, "_greet", lambda path: None)
    client = HostClient(lambda module, api, waiting: unit if module == "unit" else Down(module),
                        lambda: journal.note("stop", "HostClient.close"))
    monkeypatch.setattr(main.HostClient, "connect", staticmethod(lambda path, **kw: client))
    monkeypatch.setattr(agent_serve, "classify", lambda bot_uid: lambda cred: "cli")
    return unit


async def _terminal(path: str) -> tuple[Any, asyncio.Task[None]]:
    peer, reading = await connect_unix(path, part="cli", via=agent_serve.PART)
    await asyncio.wait_for(peer.hello(), LIMIT_S)
    return peer, reading


@pytest.mark.parametrize("late", [0.0, 0.1], ids=["at_once", "the_answer_is_still_on_its_way"])
async def test_a_host_call_in_flight_at_the_signal_answers_the_terminal_and_the_exit_follows(tmp_path, sockdir,
                                                                                            monkeypatch, late):
    """`late` — работа в потоке уже кончилась, а ответ до сокета ещё не дошёл: остановка его не обгоняет."""
    journal = Journal(monkeypatch)
    real = Peer._send

    async def send(peer: Peer, *a: Any, **kw: Any) -> None:
        await asyncio.sleep(late)
        await real(peer, *a, **kw)
    monkeypatch.setattr(Peer, "_send", send)
    unit = _held(monkeypatch, journal)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=OTHER)
    stop, task = await _up(conf, journal)
    peer, reading = await _terminal(conf.sock)
    try:
        call = asyncio.ensure_future(peer.call("channels.telegram.adapter_on", {}, actor="cli:root", idem="DUMMY-key-1"))
        assert await asyncio.to_thread(unit.inside.wait, LIMIT_S), "включение не дошло до службы хоста"
        stop.set()
        await asyncio.sleep(0.2)
        assert not task.done() and not call.done(), "остановка не дождалась вызова службы хоста в полёте"
        unit.go.set()
        with pytest.raises(RemoteError) as e:
            await asyncio.wait_for(call, LIMIT_S)
        # ответ операции, а не обрыв: бот после остановки не назовёт себя — итог «не проверен», как по сроку
        assert (e.value.name, e.value.data.get("why"), e.value.data.get("check")) == ("failed", "token", "unreachable")
        await asyncio.wait_for(task, LIMIT_S)
    finally:
        unit.go.set()
        peer.shut()
        await asyncio.gather(reading, return_exceptions=True)
        if not task.done():
            await asyncio.wait_for(task, 3 * main.TASK_STOP_S)


async def test_a_host_call_that_outlives_the_exit_limit_is_left_and_the_exit_comes_in_time(tmp_path, sockdir,
                                                                                          monkeypatch, caplog):
    journal = Journal(monkeypatch)
    unit = _held(monkeypatch, journal)
    monkeypatch.setattr(main, "EXIT_WORK_S", 0.3)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=OTHER)
    stop, task = await _up(conf, journal)
    peer, reading = await _terminal(conf.sock)
    try:
        call = asyncio.ensure_future(peer.call("channels.telegram.adapter_on", {}, actor="cli:root", idem="DUMMY-key-2"))
        assert await asyncio.to_thread(unit.inside.wait, LIMIT_S)
        with caplog.at_level(logging.WARNING, logger=main.log.name):
            stop.set()
            await asyncio.wait_for(task, LIMIT_S)
        assert [r for r in caplog.records if r.name == main.log.name and r.levelno == logging.WARNING], \
            "выход без дождавшегося вызова не сказан"
        await asyncio.gather(call, return_exceptions=True)
    finally:
        unit.go.set()
        peer.shut()
        await asyncio.gather(reading, return_exceptions=True)


async def test_the_halt_is_set_before_the_scheduler_stops(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    cores = _cores(monkeypatch)
    seen: list[bool] = []
    real = Scheduler.stop

    def stop_(sched: Scheduler, *a: Any, **kw: Any) -> Any:
        seen.append(cores[0].base.halt.is_set())
        return real(sched, *a, **kw)
    monkeypatch.setattr(Scheduler, "stop", stop_)
    stop, task = await _up(conf_of(tmp_path, sockdir, "server", bot_uid=OTHER), journal)
    stop.set()
    await asyncio.wait_for(task, 3 * main.TASK_STOP_S)
    assert seen == [True], "ждущие вызовы будятся только после остановки планировщика"


async def test_a_refusal_after_the_socket_rose_still_sets_the_halt(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    cores = _cores(monkeypatch)

    def refused(self: Any) -> None:
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(main._Engine, "start", refused)
    with pytest.raises(RuntimeError):
        await main.serve(conf_of(tmp_path, sockdir, "server", bot_uid=OTHER), asyncio.Event())
    assert journal.has("listener", "start") and cores[0].base.halt.is_set(), "отказ после сокета не поставил остановку"


def test_a_refused_start_still_waits_for_its_own_threads_up_to_the_limit(monkeypatch):
    monkeypatch.setenv("AWG_AGENT_ROLE", "server")
    monkeypatch.setenv("AWG_AGENT_BOT_UID", str(OTHER))
    monkeypatch.setattr(main, "EXIT_WORK_S", 0.2)
    exits: list[int] = []
    monkeypatch.setattr(main.os, "_exit", exits.append)
    release = threading.Event()
    stuck: list[threading.Thread] = []

    async def refused(conf: Any, stop: Any, **kw: Any) -> None:
        stuck.append(threading.Thread(target=release.wait, name="DUMMY-stuck", daemon=False))
        stuck[0].start()
        raise main.NotUp("DUMMY")
    monkeypatch.setattr(main, "serve", refused)
    try:
        assert main.main() == 1
        assert exits == [1], "отказ входа вышел, не дождавшись своих потоков"
    finally:
        release.set()
        for thread in stuck:
            thread.join(LIMIT_S)
