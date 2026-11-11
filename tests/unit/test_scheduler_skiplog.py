"""Пропуск запуска задания, пока прошлый ещё идёт (runtime/scheduler/skiplog.py):
строкой не чаще раза в минуту на задание, с числом пропусков, — общим правилом
планировщиков всех ролей (JobScheduler), а не заданием за заданием.

Цена ошибки: такт в 3 с, застрявший на медленном DNS, писал строку каждые 3 с
минутами подряд — журнал без единой другой строки; сводка без числа — не
понять, сколько тактов выпало; правило на одно задание — следующее застрявшее
снова заливает журнал.

Время — подставными часами, а не ожиданием: пропуски подаются тем же вызовом
журнала, каким их пишет APScheduler.
"""
from __future__ import annotations

import inspect
import logging
import types

import pytest
from apscheduler.events import EVENT_JOB_SUBMITTED, JobSubmissionEvent
from apscheduler.schedulers.base import BaseScheduler

from awgbot.runtime.scheduler import skiplog
from awgbot.runtime.scheduler.common import JobScheduler

pytestmark = pytest.mark.unit


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _job(job_id: str = "move_tick", name: str = "job_move_tick"):
    return types.SimpleNamespace(id=job_id, name=name)


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "awgbot.scheduler"]


def test_a_skip_storm_is_one_line_a_minute_with_the_count(caplog):
    clock = _Clock()
    log = skiplog.SkipLog(logging.getLogger("apscheduler.scheduler"), clock=clock)
    with caplog.at_level(logging.INFO):
        for _ in range(60):                                   # каждые 3 с три минуты
            log.warning(skiplog.SKIP_FMT, _job(), 1)
            clock.t += 3
    assert _lines(caplog) == [
        "задание job_move_tick пропущено: прошлый запуск ещё идёт",
        "задание job_move_tick: прошлый запуск ещё идёт — пропусков за 60 с: 20",
        "задание job_move_tick: прошлый запуск ещё идёт — пропусков за 60 с: 20",
    ]
    assert not [r for r in caplog.records if r.name == "apscheduler.scheduler"], "строка APScheduler на каждый пропуск"


def test_the_end_of_the_storm_tells_the_rest_and_starts_over(caplog):
    clock = _Clock()
    log = skiplog.SkipLog(logging.getLogger("apscheduler.scheduler"), clock=clock)
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            log.warning(skiplog.SKIP_FMT, _job(), 1)
            clock.t += 3
        log.submitted(JobSubmissionEvent(EVENT_JOB_SUBMITTED, "move_tick", "default", []))
        log.warning(skiplog.SKIP_FMT, _job(), 1)               # новая буря — снова строка сразу
    assert _lines(caplog) == [
        "задание job_move_tick пропущено: прошлый запуск ещё идёт",
        "задание job_move_tick: прошлый запуск закончился — пропусков за 15 с: 4",
        "задание job_move_tick пропущено: прошлый запуск ещё идёт",
    ]


def test_a_single_skip_ends_without_a_second_line(caplog):
    log = skiplog.SkipLog(logging.getLogger("apscheduler.scheduler"), clock=_Clock())
    with caplog.at_level(logging.INFO):
        log.warning(skiplog.SKIP_FMT, _job(), 1)
        log.submitted(JobSubmissionEvent(EVENT_JOB_SUBMITTED, "move_tick", "default", []))
    assert _lines(caplog) == ["задание job_move_tick пропущено: прошлый запуск ещё идёт"]


def test_each_job_has_its_own_minute(caplog):
    clock = _Clock()
    log = skiplog.SkipLog(logging.getLogger("apscheduler.scheduler"), clock=clock)
    with caplog.at_level(logging.INFO):
        log.warning(skiplog.SKIP_FMT, _job("a", "job_a"), 1)
        log.warning(skiplog.SKIP_FMT, _job("b", "job_b"), 1)
        clock.t += 3
        log.warning(skiplog.SKIP_FMT, _job("a", "job_a"), 1)
    assert _lines(caplog) == ["задание job_a пропущено: прошлый запуск ещё идёт",
                              "задание job_b пропущено: прошлый запуск ещё идёт"]


def test_other_lines_of_the_scheduler_go_through_as_they_were(caplog):
    log = skiplog.SkipLog(logging.getLogger("apscheduler.scheduler"), clock=_Clock())
    with caplog.at_level(logging.INFO, logger="apscheduler.scheduler"):
        log.warning("Run time of job %s was missed by %s", "job_x", "0:00:05")
        log.info("Added job %s", "job_y")
    got = [(r.name, r.levelno, r.getMessage()) for r in caplog.records]
    assert got == [("apscheduler.scheduler", logging.WARNING, "Run time of job job_x was missed by 0:00:05"),
                   ("apscheduler.scheduler", logging.INFO, "Added job job_y")]


def test_every_role_scheduler_counts_skips_and_hears_the_submissions():
    s = JobScheduler()
    assert isinstance(s._logger, skiplog.SkipLog) and s._logger is s.skips
    assert any(cb == s.skips.submitted and mask & EVENT_JOB_SUBMITTED for cb, mask in s._listeners)


def test_the_skip_line_is_the_one_apscheduler_writes():
    """Сводка узнаёт пропуск по строке APScheduler дословно: сменится она в библиотеке —
    пропуски снова пошли бы строкой каждый раз."""
    src = inspect.getsource(BaseScheduler._process_jobs)
    assert "'Execution of job \"%s\" skipped: maximum number of running '" in src
    assert '"instances reached (%d)"' in src
    assert skiplog.SKIP_FMT == 'Execution of job "%s" skipped: maximum number of running instances reached (%d)'
