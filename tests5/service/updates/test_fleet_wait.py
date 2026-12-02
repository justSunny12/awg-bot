"""Ожидание свободы перед ступенью сервера: срок от первого «занято» до принятой ступени, одно чтение занятости на
такт, срок такта — конец ожидания; отметка ожидания итога после суда хода; классы отказа `apply`.

Цена ошибки: «свободно» между двумя «занято» обнуляет срок, и ход ждёт дольше общего правила ролей; запись
ожидания переживает откат, и такт ходит раз в 15 с днями; ступень, признанная ходом невставшей, после перезапуска
говорит второе «не применилось»; отказ, после которого ничего не встанет, ход принимает за временный и ждёт срок.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates.model import BUSY_WAIT_S
from awgbot.agent.updates.store import PENDING, RUN, Store

from ._make import NEWER, VERSION, Gw, accept_apply, host_state, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _run(make, *gws: Gw):
    u = make(*gws)
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    assert u.api.fleet_start("v" + NEWER)
    return u


def _rec(u) -> dict:
    return Store(u.st.kernel).get_dict(RUN)


def _pending(u) -> str:
    return Store(u.st.kernel).get(PENDING)


def _reason(u):
    r = u.api.run().reason
    return None if r is None else (r.why, r.code)


# ── срок ожидания ────────────────────────────────────────────────────────────

def test_free_between_busy_answers_does_not_restart_the_term(make):
    u = _run(make)
    host_state(u.p, busy=True)
    u.st.tick(JOB)
    u.st.clock.shift(seconds=400)
    host_state(u.p)
    u.p.host.refuse("update.apply", "busy", why="job")
    u.st.tick(JOB)
    assert _reason(u) is None and len(u.p.host.calls_of("update.apply")) == 1
    host_state(u.p, busy=True)
    u.st.clock.shift(seconds=201)
    u.st.tick(JOB)
    assert _reason(u) == ("server_apply_failed", "busy"), "«свободно» посреди ожидания обнулило срок"


def test_an_accepted_step_ends_the_wait(make):
    u = _run(make)
    host_state(u.p, jobs=("routeprov",))
    u.st.tick(JOB)
    assert _rec(u).get("busy_at")
    u.st.clock.shift(seconds=300)
    host_state(u.p)
    got = accept_apply(u.p)
    u.st.tick(JOB)
    assert len(got) == 1 and "busy_at" not in _rec(u), "принятая ступень оставила срок ожидания"


def test_a_rollback_while_waiting_leaves_no_wait_behind(make):
    u = _run(make, Gw(1))
    host_state(u.p, jobs=("lanlists",))
    u.st.tick(JOB)
    (s1, c1), = u.p.fleet.words("upd")
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    u.st.tick(JOB)
    assert _rec(u).get("busy_at"), "ступень сервера не ждала занятость"
    upd_ack(u.st, s1, c1, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    (_, rev), = u.p.fleet.words("upd_revert")
    upd_ack(u.st, s1, rev, "reverted", version=VERSION)
    u.st.tick(JOB)
    assert u.api.run().state == "rolled_back"
    u.st.clock.shift(seconds=700)
    at = u.st.tick(JOB)
    clock = u.st.base.clock
    assert "busy_at" not in _rec(u), "откат оставил запись ожидания"
    assert at != clock.moment(clock.now() + timedelta(seconds=15)), "такт после отката ходит опросом занятости"


def test_while_waiting_the_tick_reads_the_host_once_and_comes_back_at_the_end_of_the_term(make):
    u = _run(make)
    host_state(u.p, jobs=("gwjoin",))
    u.st.tick(JOB)
    before = len(u.p.host.calls_of("update.state"))
    at = u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.state")) - before == 1, "занятость читается дважды за такт"
    clock = u.st.base.clock
    assert at == clock.moment(clock.parse(_rec(u)["busy_at"]) + timedelta(seconds=BUSY_WAIT_S))


# ── отметка ожидания итога ───────────────────────────────────────────────────

def test_a_step_judged_not_applied_by_the_run_says_nothing_on_the_next_start(make):
    u = _run(make)
    u.p.host.refuse("update.apply", "timeout")
    u.st.tick(JOB)
    assert _pending(u), "исход не узнан, а отметка ожидания итога снята"
    u.st.clock.shift(seconds=120)
    u.st.tick(JOB)
    assert _reason(u) == ("server_step_not_applied", "") and u.api.run().state == "rolled_back"
    assert _pending(u) == "", "ход рассудил ступень, а отметка осталась"
    u.restart()
    u.st.start()
    assert not u.st.events.of("evt_softwareUpdate_not_applied"), "второе слово о ступени после перезапуска"


@pytest.mark.parametrize("code, why, left", [("busy", "job", False), ("timeout", "", True),
                                             ("unavailable", "io", True)])
def test_the_pending_mark_by_the_class_of_the_refusal(make, code, why, left):
    u = _run(make)
    u.p.host.refuse("update.apply", code, why=why)
    u.st.tick(JOB)
    assert bool(_pending(u)) is left


# ── прочие отказы ────────────────────────────────────────────────────────────

def test_a_failed_spawn_rolls_back_in_the_same_tick_without_a_second_apply(make):
    u = _run(make)
    u.p.host.refuse("update.apply", "failed", why="spawn")
    u.st.tick(JOB)
    assert _reason(u) == ("server_apply_failed", "failed")
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1, "отказ, после которого ничего не встанет, повторён"
    assert _pending(u) == ""


def test_install_carries_the_kinds_of_host_jobs(make):
    u = make()
    host_state(u.p, jobs=("routeprov", "gwjoin"))
    got = u.api.install()
    assert tuple(got.jobs) == ("routeprov", "gwjoin") and got.busy is False
