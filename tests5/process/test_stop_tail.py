"""Остановка агента ждёт всю начатую работу, а не только вызов службы хоста: ход такта между двумя вызовами, вызов
провода, ещё не дошедший до службы хоста; длинное чтение её не держит; отказ службы хоста снимает работу со счёта;
весь хвост остановки укладывается в один срок от сигнала.

Цена ошибки: такт, оборванный между вызовами службы хоста, оставляет хост переделанным, а запись агента о нём
ненаписанной; ответ клиенту теряется; длинное чтение или шаг стека со своим сроком сверх общего держат процесс
до SIGKILL по сроку юнита.
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from awgbot.agent import main, serve as agent_serve
from awgbot.agent.kernel.host import Flight, HostClient
from awgbot.agent.kernel.host.errors import HostRefused
from awgbot.agent.kernel.sched import Job, OnDemand, Task
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.settings.model import KERNEL_SETTINGS
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import RemoteError
from awgbot.proto.frame import Request, Response
from tests5.kit import DictConf
from tests5.process._agent import Journal, conf_of
from tests5.process.test_main_start import _up
from tests5.process.test_stop_serve import OTHER, _held, _terminal
from tests5.roles._make import LIMIT_S
from tests5.service.kernel.test_sched import Engine


class _Iface:
    """Модуль службы хоста: обычный вызов пишет себя в журнал, длинное чтение ждёт, пока тест не отпустит, отказ —
    отказ провода."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.reading, self.release = threading.Event(), threading.Event()

    def step(self, name: str) -> str:
        self.calls.append(name)
        return name

    def conf_wait(self) -> str:
        self.reading.set()
        assert self.release.wait(LIMIT_S)
        return "DUMMY-rev"

    def broken(self) -> None:
        raise RemoteError("unavailable", {"why": "io"}, via="core")


def _client(iface: _Iface, flight: Flight | None = None) -> HostClient:
    return HostClient(lambda module, api, waiting: iface, lambda: None, flight=flight)


def test_a_tick_between_two_host_calls_holds_the_stop_and_both_calls_and_its_write_land():
    flight, iface = Flight(), _Iface()
    host, between, go, wrote = _client(iface, flight), threading.Event(), threading.Event(), []

    def tick() -> None:
        host.of("iface", object).step("one")  # type: ignore[attr-defined]
        wrote.append("DUMMY-row")
        between.set()
        assert go.wait(LIMIT_S)
        host.of("iface", object).step("two")  # type: ignore[attr-defined]
    sched = Scheduler(Engine(), DictConf(KERNEL_SETTINGS), flight=flight)
    sched.add_all([Job("traffic.sync", OnDemand(), tick)])
    runner = threading.Thread(target=sched.run_now, args=("traffic.sync",), daemon=True)
    runner.start()
    assert between.wait(LIMIT_S)
    sched.stop(0.05)                                      # остановка планировщика — до ожидания начатой работы
    assert not flight.settle(0.1), "ход такта между вызовами службы хоста отпущен остановкой"
    go.set()
    assert flight.settle(LIMIT_S), "ход такта, дошедший до конца, остановку не отпустил"
    runner.join(LIMIT_S)
    assert iface.calls == ["one", "two"] and wrote == ["DUMMY-row"]
    sched.run_now("traffic.sync")                         # после остановки ход не начинается
    assert iface.calls == ["one", "two"] and not flight.busy()


def test_a_call_taken_before_the_halt_that_has_not_reached_the_host_yet_finishes_and_answers():
    flight, iface, halt = Flight(), _Iface(), Halt()
    host, inside, go = _client(iface, flight), threading.Event(), threading.Event()

    class _Inner:
        def handle(self, session: Session, req: Request, fds: Any = ()) -> tuple[Response, list[int]]:
            inside.set()
            assert go.wait(LIMIT_S)
            return Response(req.id, result=host.of("iface", object).step("late")), []  # type: ignore[attr-defined]
    wrapped: Any = agent_serve._Halting(_Inner(), halt, flight)  # type: ignore[arg-type]
    got: list[Response] = []
    caller = threading.Thread(target=lambda: got.append(wrapped.handle(Session("cli"), Request("DUMMY.op", id=7))[0]),
                              daemon=True)
    caller.start()
    assert inside.wait(LIMIT_S)
    halt.set()
    assert not flight.settle(0.1), "принятый до остановки вызов, не дошедший до службы хоста, отпущен"
    go.set()
    assert flight.settle(LIMIT_S)
    caller.join(LIMIT_S)
    assert [(r.id, r.result) for r in got] == [(7, "late")] and iface.calls == ["late"]


def test_a_long_task_is_a_work_until_it_ends_on_the_stop():
    flight, entered = Flight(), threading.Event()
    sched = Scheduler(Engine(), DictConf(KERNEL_SETTINGS), flight=flight)

    def run(stop: threading.Event) -> None:
        entered.set()
        stop.wait(LIMIT_S)
    task = Task("peers.watch", run)
    runner = threading.Thread(target=sched._tasks._run, args=(task,), daemon=True)
    runner.start()
    assert entered.wait(LIMIT_S)
    assert flight.busy() and not flight.settle(0.05), "долгая задача — не работа процесса"
    sched.stop(LIMIT_S)
    runner.join(LIMIT_S)
    assert not runner.is_alive() and flight.settle(0.0)


def test_a_long_read_in_progress_does_not_hold_the_stop_even_inside_a_work():
    flight, iface = Flight(), _Iface()
    host = _client(iface, flight)
    long: Any = host.waiting("iface", object)
    bare = threading.Thread(target=long.conf_wait, daemon=True)
    bare.start()
    assert iface.reading.wait(LIMIT_S)
    assert flight.settle(0.05) and not flight.busy(), "длинное чтение держит остановку"
    iface.reading.clear()
    back = threading.Event()

    def worked() -> None:
        with flight.work():
            host.waiting("iface", object).conf_wait()  # type: ignore[attr-defined]
            back.set()
            assert iface.release.wait(LIMIT_S)
    inner = threading.Thread(target=worked, daemon=True)
    inner.start()
    assert iface.reading.wait(LIMIT_S)
    assert flight.settle(0.05), "длинное чтение внутри работы держит остановку"
    iface.release.set()
    assert back.wait(LIMIT_S)
    bare.join(LIMIT_S)
    inner.join(LIMIT_S)
    assert flight.settle(LIMIT_S) and not flight.busy()


def test_a_host_call_refused_brings_the_count_back_to_zero():
    flight = Flight()
    host = _client(_Iface(), flight)
    with pytest.raises(HostRefused):
        host.of("iface", object).broken()  # type: ignore[attr-defined]
    assert not flight.busy() and flight.settle(0.0)
    with flight.work():
        with pytest.raises(HostRefused):
            host.of("iface", object).broken()  # type: ignore[attr-defined]
        assert flight.busy()
    assert not flight.busy()


@pytest.fixture
def stuck(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    unit = _held(monkeypatch, journal)
    yield unit, conf_of(tmp_path, sockdir, "server", bot_uid=OTHER), journal
    unit.go.set()


async def test_a_new_call_through_the_socket_in_the_stop_window_is_closing(stuck):
    unit, conf, journal = stuck
    stop, task = await _up(conf, journal)
    peer, reading = await _terminal(conf.sock)
    try:
        held = asyncio.ensure_future(peer.call("channels.telegram.adapter_on", {}, actor="cli:root", idem="DUMMY-k1"))
        assert await asyncio.to_thread(unit.inside.wait, LIMIT_S)
        stop.set()
        with pytest.raises(RemoteError) as e:
            await asyncio.wait_for(peer.call("identity.admin", {}, actor="cli:root"), LIMIT_S)
        assert (e.value.name, e.value.data.get("why")) == ("unavailable", agent_serve.CLOSING)
        unit.go.set()
        await asyncio.gather(held, return_exceptions=True)
        await asyncio.wait_for(task, LIMIT_S)
    finally:
        unit.go.set()
        peer.shut()
        await asyncio.gather(reading, return_exceptions=True)
        if not task.done():
            await asyncio.wait_for(task, 3 * main.TASK_STOP_S)


async def test_the_whole_tail_of_the_stop_fits_one_term_from_the_signal(stuck, monkeypatch):
    unit, conf, journal = stuck
    monkeypatch.setattr(main, "EXIT_WORK_S", 0.8)
    monkeypatch.setattr(main, "TAIL_S", 0.3)
    limits: list[float] = []
    settle = Flight.settle

    def settle_(self: Flight, limit: float) -> bool:
        limits.append(limit)
        return settle(self, limit)
    monkeypatch.setattr(Flight, "settle", settle_)
    stop, task = await _up(conf, journal)
    peer, reading = await _terminal(conf.sock)
    try:
        held = asyncio.ensure_future(peer.call("channels.telegram.adapter_on", {}, actor="cli:root", idem="DUMMY-k2"))
        assert await asyncio.to_thread(unit.inside.wait, LIMIT_S)
        began = time.monotonic()
        stop.set()
        await asyncio.wait_for(asyncio.shield(task), LIMIT_S)
        took = time.monotonic() - began
        # работа держит до конца без хвоста, шаги стека — остаток: всё вместе — не позже конца с малым запасом
        assert main.EXIT_WORK_S - main.TAIL_S - 0.05 <= took <= main.EXIT_WORK_S + 0.4, took
        assert len(limits) == 1 and limits[0] <= main.EXIT_WORK_S - main.TAIL_S, "начатой работе отдан и хвост шагов"
        await asyncio.gather(held, return_exceptions=True)
    finally:
        unit.go.set()
        peer.shut()
        await asyncio.gather(reading, return_exceptions=True)
