"""Такт писем по неподтверждённым срочным событиям (`runtime/scheduler/eventsmail.py`).

Цена ошибки: срочное событие ждёт в очереди, интерфейс молчит — письма нет, потому что очередь
никто не будит; либо такт упал на отказе почты и унёс с собой планировщик.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from awgbot.runtime.scheduler import eventsmail

pytestmark = pytest.mark.integration


class _Sched:
    def __init__(self) -> None:
        self.jobs: dict[str, object] = {}

    def add_job(self, func, trigger, *, id, **kw):
        self.jobs[id] = func


def _job(events) -> object:
    sched = _Sched()
    eventsmail.add_events_escalate(sched, types.SimpleNamespace(agent=types.SimpleNamespace(events=events)))
    return sched.jobs[eventsmail.JOB_ID]


def test_the_tick_wakes_the_queue():
    calls = []
    asyncio.run(_job(types.SimpleNamespace(escalate=lambda: calls.append(1) or 0))())
    assert calls == [1]


def test_a_failing_queue_does_not_raise_from_the_tick():
    def boom():
        raise RuntimeError("DUMMY")
    asyncio.run(_job(types.SimpleNamespace(escalate=boom))())


def test_the_tick_is_among_the_jobs_of_the_server(services, fake_bot):
    from awgbot.runtime.scheduler import setup_scheduler
    assert setup_scheduler(services, fake_bot, services.db).get_job(eventsmail.JOB_ID) is not None
