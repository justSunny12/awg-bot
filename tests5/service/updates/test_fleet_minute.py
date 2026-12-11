"""Минута вернувшемуся шлюзу — одна на срок команды: считается от первой сессии, застигнутой тактом после срока
ответа, и новыми сессиями не двигается; новый срок команды — новая минута. Рядом — удержание хода, сменившегося
другим, сначала фиксируется (его откат сроком не судится), и наставший срок повтора у шлюза, которому догонять уже
нечего, снимается.

Цена ошибки: шлюз, чья сессия рвётся раньше минуты, держит ход, откат или очередь вне хода без конца (чтение службы
хоста раз в такт); удержание сменившегося хода снимается без фиксации; срок повтора, которому нечего повторять,
держит такт набора навсегда.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from awgbot.agent.updates._fleet.common import GW_STEP_MAX_S, silent
from awgbot.agent.updates.store import RUN, Store
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, upd_ack
from .test_fleet_back import FAIL, LONG_AGO, _after_run, _done, _fleet, _outside, _step, _variants

JOB = "updates.fleet"


def _short(u, ticks: int, slot: int = 1) -> None:
    """Такты по 30 с; к каждому сессия шлюза открыта заново 20 с назад — короче минуты."""
    for _ in range(ticks):
        u.st.clock.shift(seconds=30)
        u.p.fleet.gws[slot].since = u.st.clock.now() - timedelta(seconds=20)
        u.st.tick(JOB)


# ── короткие сессии: суждение приходит ───────────────────────────────────────

def test_own_step_in_a_run_with_short_sessions_is_judged(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_start("v" + NEWER)
    _step(u, 1)
    u.st.clock.shift(minutes=30)
    _short(u, 4)
    run = u.api.run()
    assert run.state in ("rolling_back", "rolled_back"), "шлюз с короткими сессиями держит ход без конца"
    assert run.reason is not None and run.reason.why == "gw_no_answer"


def test_a_command_outside_the_run_with_short_sessions_fails_once(make):
    u = _outside(make, T0)
    _short(u, 4)
    got = u.st.events.of("evt_gateway_catchup_failed")
    assert [(e.variant, e.fields["reason"]) for e in got] == [("retry", "gw_no_answer")]


def test_a_foreign_command_with_short_sessions_stops_holding_the_run(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_start("v" + NEWER)
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "why": "follow", "target": "v" + NEWER,
                                  "prev": "v" + VERSION, "state": "sent", "at": moment(T0 - timedelta(minutes=45))})
    _short(u, 4)
    assert u.p.fleet.order() == [1], "чужая команда шлюза с короткими сессиями держит ход"


def test_a_rollback_in_a_run_with_short_sessions_fails(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [1]
    u.st.clock.shift(minutes=30)
    _short(u, 4)
    run = u.api.run()
    assert run.state == "rollback_failed" and run.revert_failed == [1], "откат ждёт шлюз с короткими сессиями"


def test_a_revert_after_the_run_with_short_sessions_fails(make):
    u, store = _after_run(make)
    _short(u, 4)
    got = store.gw(1)
    assert got["state"] == "revert_failed" and got["error"]["why"] == "gw_revert_no_answer"


# ── минута одна на срок ──────────────────────────────────────────────────────

def test_the_second_session_neither_cuts_nor_restarts_the_minute(make):
    u = _outside(make, T0)
    u.st.tick(JOB)
    gw = u.p.fleet.gws[1]
    u.st.clock.shift(seconds=30)
    gw.since = u.st.clock.now()
    u.st.tick(JOB)
    assert _variants(u, "evt_gateway_catchup_failed") == [], "вторая сессия обрезала минуту"
    u.st.clock.shift(seconds=31)
    gw.since = u.st.clock.now()
    u.st.tick(JOB)
    assert _variants(u, "evt_gateway_catchup_failed") == ["retry"], "новая сессия начала минуту заново"


def test_a_new_term_of_the_command_gives_a_new_minute(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_start("v" + NEWER)
    cmd = _step(u, 1)
    gw = u.p.fleet.gws[1]
    u.st.clock.shift(minutes=31)
    gw.since = u.st.clock.now()
    u.st.tick(JOB)
    upd_ack(u.st, 1, cmd, "accepted", version=VERSION)
    u.st.clock.shift(minutes=31)
    gw.since = u.st.clock.now()
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state == "running" and run.reason is None, "минута прежнего срока отнята у нового"
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state in ("rolling_back", "rolled_back") and run.reason is not None
    assert run.reason.why == "gw_no_answer"


def test_a_mark_of_the_former_term_does_not_wake_the_tick(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_start("v" + NEWER)
    cmd = _step(u, 1)
    u.st.clock.shift(minutes=31)
    u.p.fleet.gws[1].since = u.st.clock.now()
    u.st.tick(JOB)
    u.st.clock.shift(seconds=10)
    accepted = u.st.clock.now()
    upd_ack(u.st, 1, cmd, "accepted", version=VERSION)
    u.st.tick(JOB)
    at = u.st.sched.asked.get(JOB)
    assert at is not None and datetime.fromisoformat(at) == accepted + timedelta(seconds=GW_STEP_MAX_S), \
        f"такт просит запуск по отметке прежнего срока: {at}"


def test_the_tick_after_the_first_deferral_asks_for_the_end_of_the_minute(make):
    opened = T0 - timedelta(seconds=20)
    u = _outside(make, opened)
    u.st.tick(JOB)
    at = u.st.sched.asked.get(JOB)
    assert at is not None and datetime.fromisoformat(at) == opened + timedelta(seconds=60), \
        f"такт не назвал конец минуты вернувшемуся: {at}"


@pytest.mark.parametrize("opened", ["", "DUMMY not a moment"], ids=["not_named", "not_parsed"])
def test_a_session_moment_unknown_is_judged_by_the_term_alone(make, opened):
    u = _outside(make, T0)
    c = u.api._c
    store = Store(u.st.kernel)
    st = store.gw(1)
    assert silent(c, st, {"slot": 1, "online": True, "since": opened}), "неразобранный момент сессии — отсрочка"
    assert "back" not in store.gw(1), "неразобранный момент сессии записан отметкой"


# ── удержание хода, сменившегося другим ──────────────────────────────────────

def test_a_hold_of_a_replaced_run_is_committed_before_its_revert_is_judged(make):
    u, store = _after_run(make)
    store.put_dict(RUN, {"id": "r2", "tag": "v" + VERSION, "prev": "v" + OLDER, "state": "done", "steps": [],
                         "undo": 0, "revert_failed": []})
    u.st.tick(JOB)
    assert [b for _, b in u.p.fleet.words("upd_commit")] == [{"id": "c1"}], "удержание сменившегося хода не фиксировано"
    got = store.gw(1)
    assert not got["hold"] and got["state"] == "reverting", "откат удержания судится до фиксации"
    u.st.tick(JOB)
    got = store.gw(1)
    assert got["state"] == "revert_failed" and got["error"]["why"] == "gw_revert_no_answer"
    reads = len(u.p.host.calls_of("update.state"))
    for _ in range(4):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.state")) == reads, "закрытый откат держит такт набора"


# ── срок повтора, которому нечего повторять ──────────────────────────────────

def _due_retry(make, version: str):
    u = _fleet(make, Gw(1, version=version, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    store.gw_put(1, {"id": "c1", "run": "", "why": "catchup", "target": "v" + VERSION, "prev": "v" + OLDER,
                     "state": "failed", "tries": 1, "final": False, "at": moment(T0 - timedelta(hours=1)),
                     "next_at": moment(T0 - timedelta(minutes=1))})
    u.st.tick(JOB)
    return u, store


def test_a_due_retry_of_a_gateway_newer_than_the_release_turns_into_a_revert(make):
    """Шлюз новее выпуска набора с наставшим сроком прежнего догона: догон не повторяется, шлюз ведётся вниз, срок
    догона не переживает запись возврата."""
    u, store = _due_retry(make, NEWER)
    assert u.p.fleet.words("upd") == [], "шлюзу новее выпуска ушёл догон"
    [(slot, body)] = u.p.fleet.words("upd_revert")
    assert slot == 1 and body["to"] == "v" + VERSION
    st = store.gw(1)
    assert (st["state"], st["why"], st["next_at"]) == ("reverting", "back", ""), "срок догона пережил возврат"


def test_a_due_retry_of_a_gateway_already_there_is_dropped(make):
    u, store = _due_retry(make, VERSION)
    assert u.p.fleet.said == [], "шлюзу на месте ушла команда"
    assert store.gw(1)["next_at"] == "", "наставший срок повтора не снят"
    reads = len(u.p.host.calls_of("update.state"))
    for _ in range(4):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.state")) == reads, "срок повтора держит такт набора"
