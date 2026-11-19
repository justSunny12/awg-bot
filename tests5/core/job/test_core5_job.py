"""`job` — итоги заданий службы хоста: `wait` (ждать итога до срока или ответить «идёт»),
`running` (что идёт сейчас). Задание здесь — смена порта sshd (`sshdport`).

Цена ошибки: незнакомый номер, отвеченный «идёт», — агент ждёт итога задания, которого нет
(после перезапуска службы хоста — вечно); «идёт» при готовом итоге — лишние минуты ожидания
человека; ожидание дольше потолка — вызов агента снимается по сроку провода, а исход
задания теряется.
"""
from __future__ import annotations

import pytest

from awgbot.core.job.model import JOB_ID, WAIT_MAX

from tests5.kit.core import assembly, outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.models import SshdWorld


def _blocked_job(core_system, agent):
    world = SshdWorld(core_system)
    core_system.program("sshd", args=["-t"], gate="hold", handler="tests5.kit.core.models:world_sshd",
                        state=world.state)
    job = agent.call("host.sshd_port_put", port=2222).job
    core_system.wait_started("sshd")
    return job


def test_nothing_runs_on_a_fresh_host_service(core_as):
    assert core_as("agent").call("job.running") == ()


@pytest.mark.parametrize("cls", ["agent", "open"])
def test_an_unknown_number_is_invalid_with_its_place(core_as, cls):
    err = core_as(cls).refused("job.wait", id="0" * JOB_ID, seconds=0)
    outcome.assert_refusal(err, "invalid", "unknown")
    assert str(err.data.get("path", "")).rsplit(".", 1)[-1] == "id", err


@pytest.mark.parametrize("seconds", [WAIT_MAX + 1, -1])
def test_seconds_outside_the_class_are_refused_before_any_wait(core_as, seconds):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("job.wait", {"id": "0" * JOB_ID, "seconds": seconds})
    assert getattr(e.value, "name", None) == "invalid", e.value


@pytest.mark.parametrize("bad", ["0" * (JOB_ID - 1), "0" * (JOB_ID + 1)])
def test_a_number_of_another_length_is_refused_by_its_form(core_as, bad):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("job.wait", {"id": bad, "seconds": 0})
    assert getattr(e.value, "name", None) == "invalid", e.value


def test_a_running_job_is_listed_and_waited_for_until_its_result(core_system, core_as):
    agent = core_as("agent")
    job = _blocked_job(core_system, agent)
    try:
        listed = agent.call("job.running")
        assert [(j.id, j.kind, j.ran) for j in listed] == [(job, "sshdport", None)], listed
        assert agent.call("job.wait", id=job, seconds=0).ran is None
    finally:
        core_system.open_gate("hold")
    got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
    assert got.ran is not None and got.kind == "sshdport", "итог готов, а ожидание ответило «идёт»"
    outcome.check_ran(got.ran)
    assert agent.call("job.running") == ()
    again = agent.call("job.wait", id=job, seconds=0)
    assert again.ran == got.ran, "законченный итог помнится и читается повторно тем же"


def test_the_terminal_sees_running_jobs(core_system, core_as):
    job = _blocked_job(core_system, core_as("agent"))
    try:
        assert [j.id for j in core_as("cli").call("job.running")] == [job]
    finally:
        core_system.open_gate("hold")


def test_numbers_of_a_previous_host_service_are_unknown(core_system, core_as, core_env):
    """После перезапуска службы хоста прежние номера неизвестны — вызывающий узнаёт это отказом."""
    job = _blocked_job(core_system, core_as("agent"))
    fresh = assembly.assemble(core_env)
    try:
        err = CoreCaller(assembly.dispatcher_of(fresh), "agent").refused("job.wait", id=job, seconds=0)
        outcome.assert_refusal(err, "invalid", "unknown")
    finally:
        core_system.open_gate("hold")
        assembly.close(fresh)


class _NoThread:
    """Поток, который не встаёт (потолок потоков процесса)."""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        raise RuntimeError("can't start new thread")


def test_a_job_whose_thread_did_not_start_does_not_keep_its_kind_busy(core_system, core_as, monkeypatch):
    """Поток задания не встал — задания нет: вид не остаётся «занятым» до перезапуска службы
    хоста (иначе каждое следующее задание этого вида — `busy`)."""
    import threading
    import types

    from awgbot.core.os import jobs as core_jobs
    SshdWorld(core_system)
    agent = core_as("agent")
    assert agent.call("job.running") == ()
    monkeypatch.setattr(core_jobs, "threading", types.SimpleNamespace(Thread=_NoThread))
    with pytest.raises(Exception):
        agent.call("host.sshd_port_put", port=2222)
    monkeypatch.setattr(core_jobs, "threading", threading)
    assert agent.call("job.running") == (), "задание, чей поток не встал, числится идущим"
    assert agent.call("host.sshd_port_put", port=2222).job
