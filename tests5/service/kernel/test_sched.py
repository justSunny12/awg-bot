"""Планировщик ядра (`kernel/sched.py`): регистрация по договору, сбой, пропуск по положению
сервера, один запуск за раз, «разбудить такт» коммитом нижнего.

Исполнитель расписания — подставной `Engine`: он только запоминает, что зарегистрировано, а
запуск по расписанию тест делает сам, вызывая зарегистрированную функцию.

Цена ошибки: сетевой такт без сдвига стучится наружу строго периодически (маячок); упавший такт
снимает расписание; такт-решение пишет на сервере, решения которого пишет второй; два запуска одного
такта одновременно делают одно действие дважды; такт верхнего не узнаёт о записи нижнего.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from awgbot.agent.kernel.db import Commit
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.kernel.sched import Every, Job, JobError, OnDemand
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from awgbot.proto.errors import ApiError
from tests5.kit import DictConf

from . import _make


class Engine:
    def __init__(self) -> None:
        self.added: list[tuple[Any, str, dict[str, Any]]] = []

    def add_job(self, func, trigger: str, **kw: Any) -> Any:
        self.added.append((func, trigger, kw))
        return object()


class Writes:
    def __init__(self, here: bool = True, barred: bool = False, broken: bool = False) -> None:
        self._here, self._barred, self._broken = here, barred, broken

    def here(self) -> bool:
        if self._broken:
            raise ApiError("unavailable", {"why": "DUMMY"})
        return self._here

    def barred(self) -> bool:
        return self._barred

    def held(self) -> ApiError:
        return ApiError("failed", {"why": "away"})


def make(*jobs: Job, writes: Writes | None = None):
    engine = Engine()
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    s.writes_by(writes or Writes())
    s.add_all(jobs)
    return s, engine


def fire(engine: Engine, name_hint: int = 0) -> None:
    """Запуск по расписанию — так, как его делает исполнитель."""
    engine.added[name_hint][0]()


@pytest.mark.parametrize("bad", [
    Job("traffic", Every(60), lambda: None),
    Job("traffic.Poll", Every(60), lambda: None),
    Job("traffic.poll", Every(60), lambda: None, network=True),
])
def test_a_job_out_of_the_contract_is_refused_at_registration(bad):
    with pytest.raises(JobError):
        make(bad)


@pytest.mark.parametrize("wake", [("traffic",), ("subscription",)])
def test_wake_must_name_a_module_below(wake):
    with pytest.raises(AssemblyError):
        make(Job("traffic.sync", OnDemand(), lambda: None, wake=wake))


def test_a_network_job_is_shifted_by_its_jitter_and_a_local_one_is_not():
    _, engine = make(Job("updates.check", Every(3600), lambda: None, network=True, jitter=300),
                     Job("traffic.poll", Every(60), lambda: None))
    jitters = sorted((kw.get("jitter") or 0) for _, _, kw in engine.added)
    assert jitters == [0, 300], "сетевой такт без сдвига или местный со сдвигом"


def test_a_failed_job_does_not_break_the_scheduler_and_runs_next_time():
    runs: list[int] = []

    def flaky() -> None:
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("DUMMY")

    _, engine = make(Job("traffic.poll", Every(60), flaky))
    fire(engine)
    fire(engine)
    assert runs == [1, 1], "после сбоя такт больше не идёт"


def test_a_held_write_in_a_job_is_a_skip_not_a_failure():
    def held() -> None:
        raise WriteHeld()

    _, engine = make(Job("traffic.poll", Every(60), held))
    fire(engine)                                   # не поднимается наружу исполнителю


@pytest.mark.parametrize("acts, writes, runs", [
    ("decision", Writes(here=False), False),
    ("decision", Writes(barred=True), True),
    ("host", Writes(barred=True), False),
    ("host", Writes(here=False), False),
    ("host", Writes(broken=True), False),
    ("decision", Writes(broken=True), False),
    ("", Writes(here=False, barred=True), True),
])
def test_decisions_and_host_actions_wait_for_the_position_of_the_server(acts, writes, runs):
    """Решение — пока решения пишет этот процесс; действие над хостом — ещё и пока не лишён кворума;
    порт не ответил — пропуск («не узнал» — не «можно»)."""
    ran: list[int] = []
    _, engine = make(Job("migration.watch", Every(20), lambda: ran.append(1), acts=acts), writes=writes)
    fire(engine)
    assert bool(ran) is runs


def test_one_run_at_a_time_and_a_wake_during_the_run_gives_one_more_after_it():
    gate, inside, second = threading.Event(), threading.Event(), threading.Event()
    runs: list[int] = []

    def slow() -> None:
        runs.append(1)
        if len(runs) == 1:
            inside.set()
            gate.wait(timeout=10)
        else:
            second.set()

    s, engine = make(Job("traffic.poll", Every(60), slow))
    s.start()
    try:
        first = threading.Thread(target=lambda: fire(engine))
        first.start()
        assert inside.wait(timeout=10)
        fire(engine)                               # опоздавший запуск того же такта во время хода
        assert runs == [1], "два запуска одного такта одновременно"
        s.timer().wake("traffic.poll")
        gate.set()
        first.join(timeout=10)
        assert second.wait(timeout=10), "разбуженный во время хода не исполнен после него"
    finally:
        gate.set()
        s.stop()


def test_a_commit_of_a_module_below_wakes_the_job():
    woke = threading.Event()
    s, _ = make(Job("traffic.sync", OnDemand(), lambda: woke.set(), wake=("devices",)))
    s.start()
    try:
        s.committed(Commit("data", frozenset({"devices"})))
        assert woke.wait(timeout=10), "коммит нижнего не разбудил такт"
    finally:
        s.stop()


def test_a_change_of_a_module_setting_wakes_like_its_commit():
    woke = threading.Event()
    s, _ = make(Job("traffic.sync", OnDemand(), lambda: woke.set(), wake=("settings",)))
    s.start()
    try:
        s.setting_changed(["app.scheduler.monitor_minutes"])          # настройка, которую объявляет `settings`
        assert woke.wait(timeout=10), "правка настройки нижнего не разбудила такт"
    finally:
        s.stop()
