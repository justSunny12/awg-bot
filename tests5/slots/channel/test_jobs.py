"""Такты и долгая задача модуля (`kernel/sched.py` — договор `Job`, `Task`): записи тактов —
расписание, сдвиг, кого будит коммит; сетевых тактов у слотов нет; слушатель канала — долгая задача
`slots.channel`, которая выходит по `stop` в срок остановки, закрывает свои сокеты и сессии и встаёт снова при
перезапуске (паузу перезапуска считает ядро — `tests5/service/kernel`).

Цена ошибки: такт без сдвига стучится строго периодически; такт доставки не будится правкой собственного адреса
сервера — шлюзы получают прежний `Endpoint` до следующего периода; принятие линков не будится уходом записи
устройства — хвост снятого слота держит номер; остановка процесса ждёт слушателя дольше срока или оставляет
слушающий сокет — новый процесс не встаёт на порт канала.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.sched import TASK_STOP_S, Every, OnDemand, Period

from ._make import HOST_ACTS, TASK, again, listening, until

JOBS = {"slots.liveness", "slots.terms", "slots.deliver", "slots.drift", "slots.lanmap", "slots.links", "slots.smb",
        "slots.rekey_commit"}
DELIVER_WAKE = {"identity", "devices", "peers", "resolver", "configs", "health",
                "settings"}


def _jobs(w):
    return {j.name: j for j in w.built.jobs}


def _when(job):
    return job.when() if callable(job.when) else job.when


def test_the_jobs_and_the_task_are_those_of_the_contract(w):
    assert set(_jobs(w)) == JOBS
    assert [t.name for t in w.built.tasks] == [TASK]


def test_the_liveness_tick_runs_every_30_seconds_with_a_30_percent_shift(w):
    job = _jobs(w)["slots.liveness"]
    assert _when(job) == Every(30)
    assert job.jitter == 9


def test_the_terms_tick_runs_every_30_seconds_with_a_30_percent_shift_and_acts_on_the_host(w):
    job = _jobs(w)["slots.terms"]
    assert _when(job) == Every(30)
    assert job.jitter == 9
    assert job.acts == "host" and job.wake == () and not job.network


def test_the_steps_on_the_host_run_in_the_terms_tick_and_not_in_the_liveness_tick(w, monkeypatch):
    p = w.built.api._ctx.parts
    got: list[str] = []
    for name, part, attr in (("rekey.tick", p.rekey, "tick"), ("join.tick", p.join, "tick"),
                             ("rekey.i1_tick", p.rekey, "i1_tick"), ("channel.uplinks", p.channel, "uplinks")):
        monkeypatch.setattr(part, attr, lambda name=name: got.append(name))
    w.tick("slots.liveness")
    assert got == [], "такт живости делает шаги над хостом"
    w.tick("slots.terms")
    assert got == ["rekey.tick", "join.tick", "rekey.i1_tick", "channel.uplinks"]


def test_the_delivery_follows_the_monitor_period_and_the_facts_of_the_lower_modules(w):
    job = _jobs(w)["slots.deliver"]
    assert _when(job) == Period("monitor")
    assert set(job.wake) == DELIVER_WAKE


@pytest.mark.parametrize("name, wake", [("slots.drift", None), ("slots.lanmap", {"peers"}),
                                        ("slots.smb", {"devices"})])
def test_the_monitor_ticks(w, name, wake):
    job = _jobs(w)[name]
    assert _when(job) == Period("monitor")
    if wake is not None:
        assert set(job.wake) == wake


def test_the_rekey_switch_runs_only_when_asked(w):
    """Переключение стороны сервера на новые ключи — такт по просьбе смены ключей (`Timer.after`), без расписания."""
    job = _jobs(w)["slots.rekey_commit"]
    assert _when(job) == OnDemand() and job.wake == () and not job.network


def test_the_links_tick_runs_hourly_with_a_20_percent_shift_and_wakes_on_devices(w):
    job = _jobs(w)["slots.links"]
    assert _when(job) == Every(3600)
    assert job.jitter == 720
    assert set(job.wake) == {"devices"}


def test_no_tick_goes_out_to_the_network(w):
    """Сетевых запросов наружу у модуля нет: фиды качает маршрутизация, канал ходит внутри своих линков."""
    assert [n for n, j in _jobs(w).items() if j.network] == []


def test_the_ticks_acting_on_the_host_say_so(w):
    acts = {n: j.acts for n, j in _jobs(w).items()}
    assert {n: acts[n] for n in HOST_ACTS} == {n: "host" for n in HOST_ACTS}


# ── долгая задача ────────────────────────────────────────────────────────────

def test_the_listener_leaves_on_stop_in_time_and_closes_its_sessions(w):
    w.usable_slot(1)
    lst = w.listen()
    conn, _ = w.session(1)
    assert lst.halt(TASK_STOP_S), "слушатель не вышел по stop за срок остановки"
    assert lst.error is None, f"слушатель упал на остановке: {lst.error!r}"
    assert not w.is_listening(1), "после остановки слушатель канала остался"
    assert conn.closed(), "сессия пережила остановку слушателя"
    assert until(lambda: [a["slot"] for a in w.trail.of("rider.upd.closed")] == [1])


def test_the_listener_frees_its_port_on_stop(make):
    """Настоящий сокет: после остановки порт канала свободен — новый процесс встанет на него."""
    w = make(tcp=True)
    w.usable_slot(1)
    lst = w.listen()
    assert lst.halt(TASK_STOP_S), "слушатель не вышел по stop за срок остановки"
    assert lst.error is None, f"слушатель упал на остановке: {lst.error!r}"
    assert not listening(w.server_addr(1), w.port), "после остановки порт канала всё ещё слушает"


def test_the_listener_stands_up_again_after_a_restart(w):
    gw = w.usable_slot(1)
    lst = w.listen()
    w.session(1)
    assert lst.halt()
    w.listen()
    conn, _ = w.session(1, again(gw))
    assert conn.got[0].kind == "role"
