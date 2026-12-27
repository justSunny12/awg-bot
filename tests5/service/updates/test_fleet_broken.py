"""Ошибка любого хоста возвращает весь парк: шлюз без сессии — на своём ли шаге, до него или после, — шлюз, вышедший на
связь не той версией, ожидание, которое не кончается само. Ступень сервера при живом установщике по сроку не судится.

Цена ошибки: ход идёт дальше без пропавшего шлюза, и парк остаётся вразнобой; шлюз, вернувший прежнее сам, числится
обновлённым; ход стоит вечно за выпуском, которого больше нет, или за службой хоста, которая не отвечает; шлюзы
возвращены, а установщик сервера тем временем довёл его до новой версии.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates._fleet.common import LOST_AFTER_S, STEP_MAX_S
from awgbot.agent.updates.model import BUSY_WAIT_S, GUARD_MINUTES
from awgbot.agent.updates.store import RUN, Store

from ._make import NEWER, NEWEST, OLDER, VERSION, Gw, accept_apply, host_state, release_as, rider, upd_ack
from .test_fleet_back import _done, _fleet, _step
from .test_fleet_hello_step import _back

JOB = "updates.fleet"


def _started(make, *gws: Gw):
    u = _fleet(make, *gws)
    assert u.api.fleet_start("v" + NEWER)
    return u


def _away(u, slot: int) -> None:
    u.p.fleet.gws[slot].online = False
    rider(u.st).closed(slot)
    u.st.tick(JOB)


def _failed(u) -> tuple[str, str, int | None]:
    run = u.api.run()
    return run.state, "" if run.reason is None else run.reason.why, run.failed_slot


def _commands(u) -> list[int]:
    return [s for s, _ in u.p.fleet.words("upd")]


# ── шлюз пропал ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("gone", [1, 2, 3], ids=["after_its_step", "in_its_step", "before_its_step"])
def test_a_gateway_away_for_fifteen_minutes_rolls_the_fleet_back(make, gone):
    u = _started(make, Gw(1), Gw(2), Gw(3))
    _done(u, 1, _step(u, 1))
    second = _step(u, 2)
    upd_ack(u.st, 2, second, "accepted", version=VERSION)
    _away(u, gone)
    if gone != 2:
        _done(u, 2, second)                                # шаг в пути доделан — следующего не будет
    u.st.clock.shift(seconds=LOST_AFTER_S - 1)
    due = u.st.tick(JOB)
    assert _failed(u) == ("running", "", None) and _commands(u) == [1, 2], "ход пошёл дальше без шлюза"
    clock = u.st.base.clock
    assert due == clock.moment(clock.now() + timedelta(seconds=1)), "срок пропажи такт не будит"
    u.st.clock.shift(seconds=1)
    u.st.tick(JOB)
    assert _failed(u)[1:] == ("gw_lost", gone) and u.api.run().state != "running"
    assert _commands(u) == [1, 2] and u.p.host.calls_of("update.apply") == []


def test_a_gateway_that_blinked_starts_its_term_anew(make):
    u = _started(make, Gw(1), Gw(2))
    _done(u, 1, _step(u, 1))
    for _ in range(3):
        _away(u, 1)
        u.st.clock.shift(minutes=10)
        _back(u, 1, NEWER)
        u.st.tick(JOB)
    assert u.api.run().state == "running" and _commands(u) == [1, 2]
    assert not Store(u.st.kernel).get_dict(RUN).get("off")


@pytest.mark.parametrize("version, reverted", [(VERSION, []), (NEWER, [1])], ids=["not_updated", "updated_meanwhile"])
def test_a_gateway_lost_in_its_step_is_led_by_the_facts_when_it_returns(make, version, reverted):
    """Отменённый шаг приветствие не повторяет; успел обновиться — возвращается из удержания."""
    u = _started(make, Gw(1))
    _step(u, 1)
    _away(u, 1)
    u.st.clock.shift(seconds=LOST_AFTER_S)
    u.st.tick(JOB)
    assert _failed(u) == ("rolled_back", "gw_lost", 1)
    u.p.fleet.gws[1].version = version
    assert _back(u, 1, version) == []
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == reverted and _commands(u) == [1]
    assert not Store(u.st.kernel).gw(1)["hold"] or reverted


# ── шлюз не той версии ───────────────────────────────────────────────────────

@pytest.mark.parametrize("slot, version", [(1, VERSION), (1, NEWEST), (2, OLDER), (2, NEWEST)],
                         ids=["stepped_went_back", "stepped_went_past", "waiting_went_back", "waiting_went_past"])
def test_a_gateway_of_a_wrong_version_rolls_the_fleet_back(make, slot, version):
    u = _started(make, Gw(1), Gw(2))
    _done(u, 1, _step(u, 1))
    u.p.fleet.gws[slot].version = version
    _back(u, slot, version)
    u.st.tick(JOB)
    assert _failed(u) == ("rolling_back", "gw_version", slot) and u.api.run().reason.key == version
    assert _commands(u) == [1], "шлюзу не той версии дан шаг"


def test_after_the_server_step_a_gateway_below_the_release_gets_no_step(make):
    """Сервер уже на выпуске хода: отставший шлюз — ошибка, а не ещё один шаг."""
    u = _started(make, Gw(1))
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), "steps": [["main", "v" + NEWER]], "undo": 1})
    release_as(u.monkeypatch, NEWER)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    u.st.tick(JOB)
    assert _failed(u) == ("rolling_back", "gw_version", 1) and _commands(u) == []
    assert len(u.p.host.calls_of("update.revert")) == 1


# ── ожидания конечны ─────────────────────────────────────────────────────────

def test_a_release_gone_from_the_list_rolls_back_after_its_term(make):
    u = _started(make, Gw(1))
    _done(u, 1, _step(u, 1))
    listed = list(u.p.gh.releases)
    u.p.gh.releases[:] = [r for r in listed if r["tag_name"] != "v" + NEWER]
    u.api.check()
    u.st.tick(JOB)
    assert u.api.plan().wait.why == "releases"
    u.st.clock.shift(seconds=STEP_MAX_S - 1)
    u.st.tick(JOB)
    assert u.api.run().state == "running"
    u.p.gh.releases[:] = listed                            # вернулся — срок снят
    u.api.check()
    host_state(u.p, busy=True)
    u.st.tick(JOB)
    assert not Store(u.st.kernel).get_dict(RUN).get("unlisted_at")
    u.p.gh.releases[:] = [r for r in listed if r["tag_name"] != "v" + NEWER]
    u.api.check()
    u.st.tick(JOB)
    u.st.clock.shift(seconds=STEP_MAX_S)
    u.st.tick(JOB)
    run = u.api.run()
    assert (run.state, run.reason.why, run.reason.code) == ("rolling_back", "server_apply_failed", "changed")
    assert run.failed_main


@pytest.mark.parametrize("read, code", [(False, "host"), (True, "busy")])
def test_a_host_that_stays_busy_before_a_gateway_step_rolls_back(make, read, code):
    u = _started(make, Gw(1))
    if read:
        host_state(u.p, busy=True)
    else:
        u.p.host.reset("update.state").refuse("update.state", "unavailable", why="connect")
    u.st.tick(JOB)
    u.st.clock.shift(seconds=BUSY_WAIT_S - 1)
    u.st.tick(JOB)
    assert u.api.run().state == "running" and _commands(u) == []
    u.st.clock.shift(seconds=1)
    u.st.tick(JOB)
    run = u.api.run()
    assert (run.reason.why, run.reason.code, run.failed_main) == ("server_apply_failed", code, True)


def test_a_wait_before_one_step_is_not_counted_to_the_next(make):
    u = _started(make, Gw(1), Gw(2))
    host_state(u.p, busy=True)
    u.st.tick(JOB)
    u.st.clock.shift(seconds=BUSY_WAIT_S - 1)
    host_state(u.p)
    first = _step(u, 1)
    assert "busy_at" not in Store(u.st.kernel).get_dict(RUN)
    _done(u, 1, first)
    host_state(u.p, busy=True)
    u.st.clock.shift(seconds=2)
    u.st.tick(JOB)
    assert u.api.run().state == "running", "вторая занятость судится сроком первой"


# ── ступень сервера ──────────────────────────────────────────────────────────

def _server_step(make):
    u = _started(make, Gw(1))
    _done(u, 1, _step(u, 1))
    accept_apply(u.p)
    u.st.tick(JOB)
    assert u.api.run().server_step == "apply"
    return u


def test_a_server_step_is_not_judged_while_the_installer_lives(make):
    u = _server_step(make)
    host_state(u.p, busy=True)
    u.st.clock.shift(seconds=STEP_MAX_S * 2)
    u.st.tick(JOB)
    assert u.api.run().state == "running" and u.p.fleet.words("upd_revert") == [], "шлюзы возвращены при живом установщике"
    host_state(u.p)
    u.st.tick(JOB)
    assert u.api.run().reason.why == "server_step_late" and [s for s, _ in u.p.fleet.words("upd_revert")] == [1]


def test_a_server_step_with_an_unread_installer_is_judged_by_the_term(make):
    u = _server_step(make)
    u.p.host.reset("update.state").refuse("update.state", "unavailable", why="connect")
    u.st.clock.shift(seconds=STEP_MAX_S - 1)
    u.st.tick(JOB)
    assert u.api.run().state == "running"
    u.st.clock.shift(seconds=1)
    u.st.tick(JOB)
    assert u.api.run().reason.why == "server_step_late"


@pytest.mark.parametrize("version, state", [(NEWER, "done"), (VERSION, "rolling_back")])
def test_a_guard_left_behind_is_judged_by_the_version(make, version, state):
    u = _server_step(make)
    release_as(u.monkeypatch, version)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.commit", None)
    u.restart()
    term = int(GUARD_MINUTES.default) * 60 + STEP_MAX_S
    u.st.clock.shift(seconds=term - 1)
    u.st.tick(JOB)
    assert u.api.run().state == "running"
    u.st.clock.shift(seconds=1)
    u.st.tick(JOB)
    assert u.api.run().state == state
