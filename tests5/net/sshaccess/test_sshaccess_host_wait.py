"""Сторона хоста sshaccess: задание смены порта, не кончившееся к сроку, — «не узнать», а не исход.

Цена ошибки: срок, подменённый исходом `timeout`, читается как «смена не прошла» — модуль откатывает таблицу на
прежний порт, хотя sshd мог уже слушать новый.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess._host.core import Core
from awgbot.core.job.model import Job
from tests5.kit import FakeHost

JOB = "0123456789abcdef"


def test_a_job_past_its_term_is_a_timeout_refusal_out_of_port_wait():
    host = FakeHost()
    host.answer_with("job.wait", lambda id, seconds: Job(id=id, kind="sshdport", ran=None))
    ticks = iter(range(0, 100_000, 50))                        # каждое чтение часов — на 50 с позже
    with pytest.raises(HostRefused) as e:
        Core(host, monotonic=lambda: next(ticks)).port_wait(JOB)
    assert (e.value.refusal.op, e.value.refusal.code) == ("job.wait", "timeout")
    assert host.calls_of("host.port_put_result") == [], "итог задания читается, хотя исхода нет"
