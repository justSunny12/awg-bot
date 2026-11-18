"""Самопроверка планировщика под рукой теста: регистрация по договору тактов и «разбудить такт».

Цена ошибки: стенд, который регистрирует сетевой такт без сдвига или такт, будимый модулем выше
себя, пропускает в стыковку то, что настоящий планировщик отвергнет при старте (роль не стартует);
стенд, который будит такт своим коммитом или коммитом счётчиков, прячет вечный цикл тактов.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from awgbot.agent.kernel.db import Commit
from awgbot.agent.kernel.sched import Every, Job, JobError, OnDemand
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.roles import SERVER_ORDER
from tests5.kit import ManualSched


def job(name: str, **kw) -> Job:
    return Job(name=name, when=kw.pop("when", OnDemand()), run=kw.pop("run", lambda: None), **kw)


def sched(module: str = "traffic") -> ManualSched:
    return ManualSched(module, order=SERVER_ORDER)


@pytest.mark.parametrize("bad", [
    job("devices.count"),                             # не своего модуля
    job("traffic"),                                   # без имени такта
    job("traffic.Count"),                             # не по форме
    job("traffic.poll", network=True),                # сетевой без сдвига
])
def test_a_job_out_of_the_contract_is_refused_at_registration(bad):
    s = sched()
    with pytest.raises(JobError):
        s.add_all([bad])
    assert s.jobs == {}


def test_a_name_is_taken_once():
    s = sched()
    s.add_all([job("traffic.poll")])
    with pytest.raises(JobError):
        s.add_all([job("traffic.poll")])


@pytest.mark.parametrize("wake", [("traffic",), ("subscription",), ("backups",)])
def test_wake_names_only_modules_below(wake):
    """`traffic` выше `devices` и ниже `subscription`: свой и верхний модуль в `wake` — отказ сборки."""
    with pytest.raises(AssemblyError):
        sched().add_all([job("traffic.sync", wake=wake)])


def test_a_module_absent_in_the_role_is_skipped_in_wake():
    s = sched()
    s.add_all([job("traffic.sync", wake=("devices", "gw.mon"))])
    s.committed(Commit("data", frozenset({"gw.mon"})))
    assert s.woken() == (), "модуль, которого в роли нет, разбудил такт"


def test_a_commit_of_a_module_below_wakes_the_job_and_others_do_not():
    s = sched()
    s.add_all([job("traffic.sync", wake=("devices",)), job("traffic.poll", when=Every(60))])
    s.committed(Commit("data", frozenset({"peers"})))
    s.committed(Commit("data", frozenset({"traffic"})))
    assert s.woken() == (), "такт разбужен чужим или своим коммитом"
    s.committed(Commit("data", frozenset({"devices", "peers"})))
    assert s.woken() == ("traffic.sync",)
    assert s.run_woken() == ("traffic.sync",) and s.woken() == (), "разбуженный такт исполнен не один раз"


def test_a_commit_without_owner_wakes_every_job_with_wake():
    s = sched()
    s.add_all([job("traffic.sync", wake=("devices",)), job("traffic.poll", when=Every(60))])
    s.committed(Commit("data", frozenset()))
    assert s.woken() == ("traffic.sync",)


def test_a_counters_commit_wakes_only_jobs_that_asked_for_it():
    s = sched()
    s.add_all([job("traffic.sync", wake=("devices",)), job("traffic.sum", wake=("devices",), wake_counters=True)])
    s.committed(Commit("counters", frozenset({"devices"})))
    assert s.woken() == ("traffic.sum",)


def test_the_timer_takes_only_own_jobs_and_records_the_requests():
    s = sched()
    s.add_all([job("traffic.poll")])
    t = s.timer()
    t.after("traffic.poll", 30, jitter=5)
    t.wake("traffic.poll")
    t.cancel("traffic.poll")
    assert s.requests == [("after", "traffic.poll", 30, 5), ("wake", "traffic.poll", 0, 0),
                          ("cancel", "traffic.poll", 0, 0)]
    assert s.woken() == ("traffic.poll",) and s.pending == {}
    with pytest.raises(JobError):
        t.wake("devices.count")
    with pytest.raises(JobError):
        t.wake("traffic.nosuch")


def test_a_tick_runs_the_job_and_keeps_the_moment_it_asked_for():
    s = sched()
    runs: list[int] = []
    s.add_all([job("traffic.poll", run=lambda: runs.append(1) or "2026-01-15T12:05:00+03:00")])
    assert s.tick("traffic.poll") == "2026-01-15T12:05:00+03:00"
    assert runs == [1] and s.asked == {"traffic.poll": "2026-01-15T12:05:00+03:00"}


def test_a_job_of_another_role_is_not_registered():
    s = sched()
    s.add_all([job("traffic.gw", roles=frozenset({"gateway"}))])
    assert s.jobs == {}


@dataclass(frozen=True)
class _Decl:
    key: str


def test_a_setting_change_rethinks_the_schedule_of_jobs_that_named_it():
    s = sched()
    s.add_all([job("traffic.poll", when=lambda: Every(60), rethink=(_Decl("app.traffic.step"),)),
               job("traffic.sum")])
    s.setting_changed(["app.traffic.step"])
    assert s.rethought == ["traffic.poll"] and s.when("traffic.poll") == Every(60)
