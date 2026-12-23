"""Слово хода называет, на ком обновление не удалось, и отдельно — кто после отката остался на новой версии, каждого со
своей причиной. Кто остался, решает вердикт отката один раз: шлюз, успевший до итога ответить «вернулся», и снятый слот
не остались; не остался никто — ход отменён, а не «откат не удался».

Цена ошибки: «Откат не удался: шлюз остался — GitHub не ответил»: оставшийся не назван, причина чужая, и администратор
чинит не тот шлюз; вернувшийся шлюз назван оставшимся, а набор стоит до «🔁 Повторить» при целиком вернувшемся парке.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.updates.store import GW_PREFIX, RUN, Store
from awgbot.proto import events as ev

from ._make import NEWER, OLDER, VERSION, Gw, rider, upd_ack
from .test_fleet_back import _done, _step
from .test_fleet_server_revert import STEP_MAX_S, _fail_second, _server_stepped, _to_server_revert, _up

JOB = "updates.fleet"
FETCH = {"c": "fetch"}
KEPT = {"c": "revert"}


def _cancelled(make, *slots: int, why: dict | None = None):
    """Ход до NEWER: шлюзы `slots` обновились по порядку, следующий за ними отказал — идёт откат с последнего."""
    failed = max(slots) + 1
    u = make(*[Gw(n) for n in (*slots, failed)])
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    assert u.api.fleet_start("v" + NEWER)
    for n in slots:
        _done(u, n, _step(u, n))
    upd_ack(u.st, failed, _step(u, failed), "failed", version=VERSION, why=why or FETCH)
    u.st.tick(JOB)
    return u, failed


def _revert(u) -> tuple[int, dict]:
    return u.p.fleet.words("upd_revert")[-1]


def _answer(u, state: str, why: dict | None = None) -> int:
    """Шлюз, которого сейчас откатывают, ответил; следующий такт ведёт откат дальше."""
    slot, body = _revert(u)
    upd_ack(u.st, slot, body, state, version=VERSION if state == "reverted" else NEWER, why=why)
    if state == "reverted":
        u.p.fleet.gws[slot].version = VERSION
    u.st.tick(JOB)
    return slot


def _said(u, variant: str) -> list[dict]:
    return [e.fields for e in u.st.events.of(ev.evt_softwareUpdate_fleet_progress) if e.variant == variant]


def _slot(n: int) -> dict:
    return {"id": n, "name": f"gw{n}"}


# ── кто остался и почему ─────────────────────────────────────────────────────

def test_the_one_that_stayed_is_named_with_its_own_reason(make):
    u, failed = _cancelled(make, 1)
    _answer(u, "revert_failed", KEPT)
    [f] = _said(u, "rollback_failed")
    assert f["stayed"] == [{"slot": _slot(1), "version": NEWER, "reason": "gateway", "code": "revert"}]
    assert f["failed_slot"] == _slot(failed) and (f["reason"], f["code"]) == ("gateway", "fetch")


def test_silence_on_the_revert_is_the_reason_of_the_silent_one(make):
    u, _failed = _cancelled(make, 1)
    u.st.clock.shift(minutes=31)
    u.p.fleet.gws[1].since = u.st.clock.now()
    u.st.tick(JOB)
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    [f] = _said(u, "rollback_failed")
    assert f["stayed"] == [{"slot": _slot(1), "version": NEWER, "reason": "gw_revert_no_answer"}]


def test_each_system_text_stays_with_its_host(make):
    u, _failed = _cancelled(make, 1, why={"c": "install", "d": "DUMMY installer"})
    _answer(u, "revert_failed", {"c": "host", "d": "DUMMY unit"})
    [f] = _said(u, "rollback_failed")
    assert (f["stayed"][0]["os"], f["os"]) == ("DUMMY unit", "DUMMY installer")


def test_two_that_stayed_are_named_in_the_order_of_the_rollback(make):
    u, _failed = _cancelled(make, 1, 2)
    assert [_answer(u, "revert_failed", why) for why in (KEPT, {"c": "busy"})] == [2, 1]
    [f] = _said(u, "rollback_failed")
    assert [(x["slot"]["id"], x["code"]) for x in f["stayed"]] == [(2, "revert"), (1, "busy")]


@pytest.mark.parametrize("why", ["server_no_prev", "server_not_back"])
@pytest.mark.parametrize("gateway", ["reverted", "revert_failed"])
def test_the_server_that_stayed_goes_first_with_its_reason(make, why, gateway):
    """Причина сервера — у него в перечне; верхняя — с чем ход отменён, даже когда сервер остался."""
    u, c2 = _to_server_revert(make)
    if why == "server_no_prev":
        u.p.host.answer("update.revert_ready", False)
        _fail_second(u, c2)
    else:
        u.p.host.answer("update.revert_ready", True)
        u.p.host.refuse("update.revert", "failed", why="spawn")
        _fail_second(u, c2)
        u.st.clock.shift(seconds=STEP_MAX_S + 1)
        u.st.tick(JOB)
    _answer(u, gateway, KEPT if gateway == "revert_failed" else None)
    [f] = _said(u, "rollback_failed")
    assert f["stayed"][0] == {"version": NEWER, "reason": why}
    assert [x["slot"]["id"] for x in f["stayed"][1:]] == ([1] if gateway == "revert_failed" else [])
    assert f["reason"] == "gateway" and f["failed_slot"] == _slot(2)


def test_the_server_goes_first_even_when_a_gateway_was_judged_before_it(make):
    """Шлюз 2 обновился после ступени сервера: откат идёт с него, и не вернулся он раньше сервера."""
    u = _server_stepped(make, Gw(1), Gw(2, online=False), Gw(3, online=False))
    u.p.host.answer("update.commit", None)
    u.p.host.answer("update.revert_ready", False)
    _up(u)
    for n in (2, 3):
        u.p.fleet.gws[n].online = True
        rider(u.st).opened(n, VERSION)
    _done(u, 2, _step(u, 2))
    upd_ack(u.st, 3, _step(u, 3), "failed", version=VERSION, why=FETCH)
    u.st.tick(JOB)
    assert _answer(u, "revert_failed", KEPT) == 2
    assert _answer(u, "reverted") == 1
    [f] = _said(u, "rollback_failed")
    assert [x.get("slot", {}).get("id") for x in f["stayed"]] == [None, 2]


# ── вердикт: кто остался к итогу хода ────────────────────────────────────────

def _judged_silent(make):
    """Шлюз 2 промолчал весь срок отката и рассужен, за ним откатывается шлюз 1."""
    u, _failed = _cancelled(make, 1, 2)
    slot, body = _revert(u)
    assert slot == 2
    u.st.clock.shift(minutes=31)
    u.p.fleet.gws[2].since = u.st.clock.now()
    u.st.tick(JOB)
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    assert _revert(u)[0] == 1 and u.api.run().revert_failed == [2]
    return u, body


def test_a_late_return_before_the_verdict_leaves_nobody_behind(make):
    u, body = _judged_silent(make)
    upd_ack(u.st, 2, body, "reverted", version=VERSION)
    _answer(u, "reverted")
    run = u.api.run()
    assert (run.state, run.revert_failed) == ("rolled_back", []), "вернувшийся шлюз назван оставшимся"
    assert _said(u, "rollback_failed") == [] and len(_said(u, "rolled_back")) == 1


def test_a_late_return_leaves_only_the_other_one(make):
    u, body = _judged_silent(make)
    upd_ack(u.st, 2, body, "reverted", version=VERSION)
    _answer(u, "revert_failed", KEPT)
    [f] = _said(u, "rollback_failed")
    assert [x["slot"]["id"] for x in f["stayed"]] == [1] and u.api.run().revert_failed == [1]


def test_a_late_reason_before_the_verdict_replaces_the_silence(make):
    u, body = _judged_silent(make)
    upd_ack(u.st, 2, body, "revert_failed", version=NEWER, why=KEPT)
    _answer(u, "reverted")
    [f] = _said(u, "rollback_failed")
    assert [(x["slot"]["id"], x["reason"], x["code"]) for x in f["stayed"]] == [(2, "gateway", "revert")]


def test_a_removed_slot_did_not_stay(make):
    u, _body = _judged_silent(make)
    del u.p.fleet.gws[2]
    _answer(u, "reverted")
    assert u.api.run().state == "rolled_back" and _said(u, "rollback_failed") == []


def test_a_late_return_after_the_verdict_changes_the_record_and_not_the_word(make):
    """Итог сказан: второго слова нет, перечень хода прежний, правда — в записи шлюза."""
    u, _failed = _cancelled(make, 1)
    slot, body = _revert(u)
    _answer(u, "revert_failed", KEPT)
    upd_ack(u.st, slot, body, "reverted", version=VERSION)
    u.st.tick(JOB)
    assert len(_said(u, "rollback_failed")) == 1 and u.api.run().revert_failed == [1]
    assert u.api.gateway(1).step.state == "reverted"


def test_the_verdict_is_one_line_of_the_journal_with_everyone_who_stayed(make, caplog):
    u, _failed = _cancelled(make, 1, 2)
    caplog.set_level(logging.WARNING, logger="awgbot.agent.updates")
    caplog.clear()
    _answer(u, "revert_failed", KEPT)
    _answer(u, "revert_failed", {"c": "busy"})
    [line] = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.module == "rollback"]
    assert "2 (gateway:revert)" in line and "1 (gateway:busy)" in line


# ── кого откат не застал на связи ────────────────────────────────────────────

def _away_then_cancelled(make, *away: int):
    """Шлюзы 1 и 2 обновились, `away` из них пропали со связи, третий отказал: откат идёт без пропавших."""
    u = make(Gw(1), Gw(2), Gw(3))
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    assert u.api.fleet_start("v" + NEWER)
    for n in (1, 2):
        _done(u, n, _step(u, n))
    for n in away:
        u.p.fleet.gws[n].online = False
    upd_ack(u.st, 3, _step(u, 3), "failed", version=VERSION, why=FETCH)
    u.st.tick(JOB)
    return u


def test_a_cancelled_run_names_the_updated_gateway_that_is_not_connected(make):
    u = _away_then_cancelled(make, 2)
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert f["absent"] == [_slot(2)], "шлюз на новой версии без связи не назван"
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, NEWER)
    u.st.tick(JOB)
    assert _revert(u)[0] == 2, "обещанный возврат не отдан вышедшему на связь"


def test_everyone_the_rollback_missed_is_named(make):
    [f] = _said(_away_then_cancelled(make, 1, 2), "rolled_back")
    assert [x["id"] for x in f["absent"]] == [1, 2]


def test_a_gateway_lost_during_the_rollback_is_named_too(make):
    u, _failed = _cancelled(make, 1)
    u.p.fleet.gws[1].online = False
    u.st.clock.shift(minutes=16)
    u.st.tick(JOB)
    [f] = _said(u, "rolled_back")
    assert f["absent"] == [_slot(1)]


def test_a_gateway_that_is_not_to_return_is_not_named(make):
    """Вернувшийся и пропавший после этого; не дошедший до обновления и выключенный; снятый с хода."""
    u, failed = _cancelled(make, 1, 2)
    assert _answer(u, "reverted") == 2
    u.p.fleet.gws[2].online = u.p.fleet.gws[failed].online = False
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert "absent" not in f


@pytest.mark.parametrize("record, slot", [({"hold": False}, {}), ({"run": "00000000"}, {}), ({}, {"usable": False}),
                                          ({}, {"version": "5.9.9"})],
                         ids=["holds_nothing", "another_run", "not_usable", "unknown_release"])
def test_a_gateway_that_would_not_be_returned_is_not_promised(make, record, slot):
    """Возврат обещан ровно тому, кому его отдаст ведение вне хода: из удержания этого хода, участнику."""
    u = _away_then_cancelled(make, 2)
    store = Store(u.st.kernel)
    store.gw_put(2, {**store.get_dict(f"{GW_PREFIX}2"), **record})
    for name, value in slot.items():
        setattr(u.p.fleet.gws[2], name, value)
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert "absent" not in f


def test_a_gateway_back_before_the_outcome_is_returned_and_not_called_absent(make):
    u = _away_then_cancelled(make, 2)
    u.p.fleet.gws[2].online = True
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert "absent" not in f
    rider(u.st).opened(2, NEWER)
    u.st.tick(JOB)
    assert _revert(u)[0] == 2


@pytest.mark.parametrize("back", [False, True], ids=["still_away", "back_before_the_outcome"])
def test_the_failed_rollback_names_the_one_that_missed_it_and_returns_nobody(make, back):
    """После «откат не удался» команд шлюзам нет до «🔁 Повторить»: пропустивший откат остался на новой версии."""
    u = _away_then_cancelled(make, 2)
    u.p.fleet.gws[2].online = back
    _answer(u, "revert_failed", KEPT)
    [f] = _said(u, "rollback_failed")
    assert f["absent"] == [_slot(2)] and [x["slot"]["id"] for x in f["stayed"]] == [1]
    u.p.fleet.gws[2].online, before = True, len(u.p.fleet.words("upd_revert"))
    rider(u.st).opened(2, NEWER)
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd_revert")) == before


# ── на ком обновление не удалось ─────────────────────────────────────────────

def test_the_word_of_the_rollback_tells_the_failed_one_from_the_one_going_back(make):
    u, failed = _cancelled(make, 1)
    going = _said(u, "rolling_back")[-1]
    assert (going["failed_slot"], going["slot"]) == (_slot(failed), _slot(1))
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert f["failed_slot"] == _slot(failed) and "slot" not in f and "stayed" not in f


def test_a_run_cancelled_by_the_server_step_names_no_gateway(make):
    u, _failed = _cancelled(make, 1)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), "failed_on": "main",
                         "reason": {"why": "server_step_not_applied"}, "reason_main": {"why": "server_not_back"}})
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert "failed_slot" not in f and f["reason"] == "server_step_not_applied"


def test_a_removed_gateway_that_failed_is_named_by_its_number(make):
    u, failed = _cancelled(make, 1)
    del u.p.fleet.gws[failed]
    _answer(u, "reverted")
    [f] = _said(u, "rolled_back")
    assert f["failed_slot"] == {"id": failed, "name": ""}
