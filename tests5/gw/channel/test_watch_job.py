"""Объявление сторожа канала ядру: первый запуск — на старте процесса, дальше — коммитом `gw.host`; долгая задача
сессии его не будит.

Цена ошибки: сторож без запуска на старте не узнаёт, что конфиг линка пропал до перезапуска (коммита `gw.host` о том,
что не сменилось, не будет) — клиент вечно стучится в несуществующий линк; без побудки коммитом `gw.host` сессия
висит на прежнем порту после смены порта документом, а погашенный клиент не поднимается при вернувшемся конфиге.
"""
from __future__ import annotations

from awgbot.agent.kernel.sched import OnStart

from ._make import WATCH, wait


def _job(ch):
    return {j.name: j for j in ch.st.built.jobs}[WATCH]


def test_the_watch_runs_once_on_start_and_then_on_commits_of_the_gateway_plumbing(ch):
    job = _job(ch)
    assert isinstance(job.when, OnStart) and job.when.delay == 0, job.when
    assert tuple(job.wake) == ("gw.host",)


def test_a_commit_of_the_gateway_plumbing_wakes_the_watch(ch):
    ch.st.sched.run_woken()
    ch.st.commit_of("gw.host")
    assert WATCH in ch.st.sched.woken()


def test_the_session_task_does_not_wake_the_watch_itself(ch):
    ch.scene.conf = None                             # попытка не идёт: задача сразу встаёт в паузу
    ch.run()
    assert wait(lambda: ch.waiter.count() >= 1), "долгая задача сессии не встала в паузу"
    assert WATCH not in ch.st.sched.woken(), "старт долгой задачи будит сторожа вторым запуском"
