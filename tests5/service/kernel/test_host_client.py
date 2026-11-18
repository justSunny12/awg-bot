"""Клиент службы хоста в ядре агента (`kernel/host/`): отказ одной формы, временность, ожидание задания.

Цена ошибки: отказ службы хоста приходит модулю каждый раз другой формы — модуль не отличает «занято»
от «нет программы» и либо повторяет бесполезное, либо сдаётся на временном; текст ошибки системы
попадает в код решения; ожидание задания висит дольше своего срока или выдаёт «идёт» за исход.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefusal, HostRefused, api_error, later, refusal, wait
from awgbot.core.job.model import WAIT_MAX, Job, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError, RemoteError
from tests5.kit import FakeHost

JOB = "DUMMY0123456789a"


def test_a_wire_refusal_becomes_a_host_refusal_one_to_one():
    e = RemoteError("failed", {"why": "exit", "detail": "DUMMY: exit 2", "path": "/etc/awg/x.conf", "code": 2,
                               "program": "ss"}, via="core")
    assert refusal("iface.heads", e) == HostRefusal(op="iface.heads", code="failed", why="exit",
                                                    detail="DUMMY: exit 2", path="/etc/awg/x.conf"), \
        "отказ провода переведён не один в один (или влились прочие данные)"


def test_a_refusal_without_reason_has_empty_parts():
    assert refusal("unit.state", RemoteError("timeout", {}, via="core")) == HostRefusal(op="unit.state",
                                                                                         code="timeout")


def test_the_refusal_of_a_module_operation_says_it_came_from_the_host_service():
    err = api_error(HostRefusal(op="host.port_busy", code="busy", why="lock", detail="DUMMY"))
    assert isinstance(err, ApiError)
    assert (err.name, err.data) == ("unavailable", {"via": "core", "op": "host.port_busy", "code": "busy",
                                                    "why": "lock", "detail": "DUMMY"})
    with_path = api_error(HostRefusal(op="files.export", code="failed", why="read", path="/etc/awg/a.conf"))
    assert with_path.data["path"] == "/etc/awg/a.conf", "файл, названный службой хоста, потерян"


@pytest.mark.parametrize("code, why, temporary", [
    ("busy", "lock", True), ("busy", "", True),
    ("unavailable", "absent", True), ("unavailable", "connect", True), ("unavailable", "unsent", True),
    ("unavailable", "program", False), ("unavailable", "scripts", False),
    ("failed", "exit", False), ("timeout", "", False), ("denied", "class", False), ("invalid", "shape", False),
    ("limit", "out", False), ("stale", "", False),
])
def test_only_busy_and_an_absent_host_service_are_worth_a_retry(code, why, temporary):
    assert later(HostRefusal(op="x.y", code=code, why=why)) is temporary


def test_the_exception_carries_the_refusal():
    r = HostRefusal(op="unit.restart", code="failed", why="restart")
    assert HostRefused(r).refusal is r


def running() -> Job:
    return Job(id=JOB, kind="sshdport", ran=None)


def done() -> Job:
    return Job(id=JOB, kind="sshdport", ran=Ran("ok", how="done"))


def test_waiting_for_a_job_ends_with_its_outcome():
    host = FakeHost()
    host.answer("job.wait", running()).answer("job.wait", done())
    got = wait(host, Started(JOB), 60)                          # type: ignore[arg-type]
    assert got == done()
    asked = host.calls_of("job.wait")
    assert len(asked) == 2 and all(a["id"] == JOB for a in asked)
    assert all(0 <= a["seconds"] <= WAIT_MAX for a in asked), "одно чтение ждёт дольше предела службы хоста"


def test_a_job_past_its_term_is_a_timeout_refusal_not_an_outcome():
    """Срок вышел — исход неизвестен (`timeout`), а не «не сделано»."""
    host = FakeHost()
    host.answer("job.wait", running())
    ticks = iter(range(0, 10_000, 20))                          # каждое чтение часов — на 20 с позже
    with pytest.raises(HostRefused) as e:
        wait(host, Started(JOB), 1, monotonic=lambda: float(next(ticks)))   # type: ignore[arg-type]
    assert e.value.refusal.code == "timeout" and e.value.refusal.op == "job.wait"
    assert len(host.calls_of("job.wait")) < 10, "срок вышел, а опрос шёл дальше"


def test_a_refusal_of_the_wait_is_passed_as_is():
    host = FakeHost()
    host.refuse("job.wait", "invalid", why="unknown")
    with pytest.raises(HostRefused) as e:
        wait(host, Started(JOB), 30)                            # type: ignore[arg-type]
    assert (e.value.refusal.code, e.value.refusal.why) == ("invalid", "unknown")
