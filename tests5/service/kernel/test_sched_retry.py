"""Сбой такта без расписания (`OnDemand`): повтор с растущей паузой вместо потерянного повода.

Цена ошибки: такт, которого будят только поводы (коммит нижнего, просьба модуля, момент прошлого хода),
падает разовым отказом базы — и повод пропадает; такт стоит до следующего повода, которого может не быть
до перезапуска процесса (сопряжение шлюза навсегда «на полпути»).

Исполнитель расписания — подставной: только запоминает задания; монотонные часы — тестовые, поэтому срок
повтора виден точно через `due()`. Повтор, который исполнил бы поток планировщика, тест снимает сам
(`Timer.cancel`) и зовёт ход заново — как поток, когда срок наступил.
"""
from __future__ import annotations

import logging
from typing import Any

import pytest

from awgbot.agent.kernel.db import Commit
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.sched import (FAIL_RETRY_MAX_S, FAIL_RETRY_S, MIN_WAKE_GAP_S, Daily, Every, Job, OnDemand,
                                       OnStart)
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from tests5.kit import DictConf

from . import _make

NAME = "traffic.sync"


class Engine:
    def __init__(self) -> None:
        self.added: list[tuple[Any, str, dict[str, Any]]] = []

    def add_job(self, func, trigger: str, **kw: Any) -> Any:
        self.added.append((func, trigger, kw))
        return object()


class Writes:
    def here(self) -> bool:
        return True

    def barred(self) -> bool:
        return False


class Mono:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Run:
    """Ход такта: сбой, пока `fail` истинно; иначе — удача; `inside` — что сделать до исхода."""

    def __init__(self) -> None:
        self.fail = True
        self.calls = 0
        self.inside: Any = None
        self.error: Exception = RuntimeError("DUMMY")

    def __call__(self) -> None:
        self.calls += 1
        if self.inside is not None:
            self.inside()
        if self.fail:
            raise self.error


def make(when: Any = None, **kw: Any):
    mono, run, engine = Mono(), Run(), Engine()
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono)
    s.writes_by(Writes())
    s.add_all([Job(NAME, when if when is not None else OnDemand(), run, **kw)])
    return s, mono, run, engine


def due_run(s, mono: Mono) -> None:
    """Срок повтора наступил: поток планировщика снимает его и исполняет ход."""
    mono.now += s.due()[NAME]
    s._due.pop(NAME, None)             # повтор после сбоя — повод, а не отложенный запуск: `Timer.cancel` его не снимает
    s._later.pop(NAME, None)
    s.run_now(NAME)


def test_a_failed_on_demand_run_is_retried_with_a_doubling_pause_up_to_the_ceiling():
    s, mono, run, _ = make()
    s.run_now(NAME)
    pauses = [s.due()[NAME]]
    for _ in range(6):
        due_run(s, mono)
        pauses.append(s.due()[NAME])
    assert pauses == [60.0, 120.0, 240.0, 480.0, 900.0, 900.0, 900.0], "лестница пауз повтора не та"
    assert FAIL_RETRY_S == 60 and FAIL_RETRY_MAX_S == 900
    assert s.failures() == {NAME: 7} and run.calls == 7


def test_a_successful_run_resets_the_count_of_failures_in_a_row():
    s, mono, run, _ = make()
    s.run_now(NAME)
    due_run(s, mono)
    assert s.due() == {NAME: 120.0}
    run.fail = False
    due_run(s, mono)
    assert s.due() == {}, "удачный ход оставил повтор"
    run.fail = True
    mono.now += 10
    s.run_now(NAME)
    assert s.due() == {NAME: float(FAIL_RETRY_S)}, "после удачи пауза не с первой"


def test_a_commit_during_the_wait_for_the_retry_runs_the_job_at_once():
    s, mono, _, _ = make(wake=("devices",))
    s.run_now(NAME)
    mono.now += 5
    s.committed(Commit("data", frozenset({"devices"})))
    assert s.due() == {NAME: 0.0}, "побудка коммитом ждёт повтора после сбоя"


def test_an_earlier_reason_to_wake_is_not_pushed_back_by_the_retry():
    s, mono, run, _ = make(wake=("devices",))

    def commit_below() -> None:
        mono.now += 0.5
        s.committed(Commit("data", frozenset({"devices"})))

    run.inside = commit_below
    s.run_now(NAME)
    assert s.due() == {NAME: MIN_WAKE_GAP_S - 0.5}, "повтор после сбоя отодвинул повод от коммита во время хода"


def test_a_network_job_is_retried_with_its_jitter():
    s, _, _, _ = make(network=True, jitter=30)
    s.run_now(NAME)
    assert FAIL_RETRY_S <= s.due()[NAME] <= FAIL_RETRY_S + 30


def test_a_failure_while_the_process_stops_sets_no_retry():
    s, _, run, _ = make()
    run.inside = lambda: s.stop(limit=0)
    s.run_now(NAME)
    assert s.failures() == {NAME: 1} and s.due() == {}, "повтор поставлен останавливающемуся процессу"


@pytest.mark.parametrize("when", [Every(60), Daily(3, 0)])
def test_a_failed_run_of_a_scheduled_job_waits_for_its_schedule(when):
    s, _, _, engine = make(when)
    engine.added[0][0]()                           # запуск по расписанию — как его делает исполнитель
    engine.added[0][0]()
    assert s.failures() == {NAME: 2} and s.due() == {}, "такт с расписанием получил повтор вне его"


def test_a_failed_run_of_a_job_at_start_is_retried_like_one_on_demand():
    """Повод такта старта — сам старт процесса: после сбоя его не повторит никто."""
    s, mono, run, _ = make(OnStart(0))
    s.run_now(NAME)
    pauses = [s.due()[NAME]]
    for _ in range(5):
        due_run(s, mono)
        pauses.append(s.due()[NAME])
    assert pauses == [60.0, 120.0, 240.0, 480.0, 900.0, 900.0], "лестница пауз повтора такта старта не та"
    run.fail = False
    due_run(s, mono)
    assert s.due() == {}, "удачный ход такта старта оставил запуск"
    run.fail = True
    mono.now += 10
    s.run_now(NAME)
    assert s.due() == {NAME: float(FAIL_RETRY_S)}, "после удачи пауза не с первой"


def test_the_line_of_a_failed_job_at_start_names_the_retry(caplog):
    s, _, _, _ = make(OnStart(0))
    with caplog.at_level(logging.ERROR, logger="awgbot.kernel.sched"):
        s.run_now(NAME)
    lines = [r for r in caplog.records if r.name == "awgbot.kernel.sched" and NAME in r.getMessage()]
    assert len(lines) == 1 and lines[0].exc_info is not None and lines[0].args == (NAME, FAIL_RETRY_S), \
        "строка сбоя такта старта обещает не тот запуск"


def test_a_job_at_start_that_failed_and_then_named_a_moment_runs_at_that_moment():
    from datetime import timedelta

    from tests5.kit.clock import FakeClock

    clock, mono, run = FakeClock(), Mono(), Run()
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono, clock=clock)
    s.writes_by(Writes())
    later = {"at": None}

    def go() -> Any:
        run()
        return later["at"]

    s.add_all([Job(NAME, OnStart(0), go)])
    s.run_now(NAME)
    assert s.due() == {NAME: float(FAIL_RETRY_S)}
    run.fail = False
    later["at"] = (clock.now() + timedelta(seconds=300)).isoformat()
    due_run(s, mono)
    assert s.due() == {NAME: 300.0}, "момент удачного хода после сбоя не стал запуском"


def test_a_network_job_at_start_is_retried_with_its_jitter():
    s, _, _, _ = make(OnStart(0), network=True, jitter=30)
    s.run_now(NAME)
    assert FAIL_RETRY_S <= s.due()[NAME] <= FAIL_RETRY_S + 30


def test_a_failure_at_start_while_the_process_stops_sets_no_retry():
    s, _, run, _ = make(OnStart(0))
    run.inside = lambda: s.stop(limit=0)
    s.run_now(NAME)
    assert s.failures() == {NAME: 1} and s.due() == {}


def test_a_failure_is_logged_with_its_trace(caplog):
    s, _, _, _ = make()
    with caplog.at_level(logging.ERROR, logger="awgbot.kernel.sched"):
        s.run_now(NAME)
    records = [r for r in caplog.records if r.name == "awgbot.kernel.sched" and NAME in r.getMessage()]
    assert len(records) == 1 and records[0].exc_info is not None, "сбой проглочен без трассы"


# ── замок записи не взят ─────────────────────────────────────────────────────

def _busy_lines(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "awgbot.kernel.sched" and NAME in r.getMessage()]


def test_a_busy_database_in_an_on_demand_run_is_one_warning_without_a_trace_and_a_retry(caplog):
    s, _, run, _ = make()
    run.error = WriteBusy()
    with caplog.at_level(logging.DEBUG, logger="awgbot.kernel.sched"):
        s.run_now(NAME)
    lines = _busy_lines(caplog)
    assert [(r.levelno, r.exc_info) for r in lines] == [(logging.WARNING, None)], "занятая база — не одна строка без трассы"
    assert s.due() == {NAME: float(FAIL_RETRY_S)} and s.failures() == {NAME: 1}


@pytest.mark.parametrize("when", [Every(60), Daily(3, 0)])
def test_a_busy_database_in_a_scheduled_run_is_one_warning_and_waits_for_the_schedule(caplog, when):
    s, _, run, engine = make(when)
    run.error = WriteBusy()
    with caplog.at_level(logging.DEBUG, logger="awgbot.kernel.sched"):
        engine.added[0][0]()
    lines = _busy_lines(caplog)
    assert [(r.levelno, r.exc_info) for r in lines] == [(logging.WARNING, None)], "занятая база — не одна строка без трассы"
    assert s.due() == {} and s.failures() == {NAME: 1}, "такт с расписанием получил повтор вне его"


@pytest.mark.parametrize("op, code, why, calm", [
    ("route.provision", "unavailable", "absent", True), ("route.provision", "busy", "job", True),
    ("job.wait", "unavailable", "closed", True), ("job.wait", "timeout", "job", True),
    ("job.wait", "invalid", "unknown", True), ("route.provision", "failed", "script", False),
    ("unit.state", "invalid", "unknown", False),
])
@pytest.mark.parametrize("when", [OnStart(0), OnDemand(), Every(60)])
def test_a_host_refusal_that_is_not_an_outcome_is_one_warning_without_a_trace(caplog, op, code, why, calm, when):
    """Отказ службы хоста, который не итог, — очередь, а не поломка: одна строка без трассы с кодом отказа, счёт и
    повтор — по правилу сбоя; отказ живой службы хоста по существу — строка с трассой, как прежде."""
    from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
    s, _, run, engine = make(when)
    run.error = HostRefused(HostRefusal(op=op, code=code, why=why))
    with caplog.at_level(logging.DEBUG, logger="awgbot.kernel.sched"):
        if isinstance(when, Every):
            engine.added[0][0]()
        else:
            s.run_now(NAME)
    lines = _busy_lines(caplog)
    assert len(lines) == 1 and (lines[0].exc_info is None) is calm, lines[0].getMessage()
    assert (lines[0].levelno == logging.WARNING) is calm
    assert (code in lines[0].getMessage()) is calm, "в строке без трассы нет кода отказа"
    if isinstance(when, Every):
        assert s.due() == {} and s.failures() == {NAME: 1}, "такт с расписанием получил повтор вне его"
    else:
        assert s.due() == {NAME: float(FAIL_RETRY_S)} and s.failures() == {NAME: 1}
        assert lines[0].args[-1] == FAIL_RETRY_S


def test_the_line_of_a_busy_database_carries_the_word_of_the_exception(caplog):
    """Слово занятой базы — у исключения, одно: строка такта и строка задачи берут его оттуда."""
    from awgbot.agent.kernel.schedlog import task_failed
    word = str(WriteBusy())
    assert word, "у отказа замка записи нет текста"
    s, _, run, _ = make()
    run.error = WriteBusy()
    with caplog.at_level(logging.DEBUG, logger="awgbot.kernel.sched"):
        s.run_now(NAME)
        task_failed("peers.watch", WriteBusy(), 5.0, False)
    got = [r for r in caplog.records if r.name == "awgbot.kernel.sched"]
    assert [(r.args[0], str(r.args[1])) for r in got] == [(NAME, word), ("peers.watch", word)]
