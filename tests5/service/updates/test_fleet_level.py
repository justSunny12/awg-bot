"""Шлюзы ниже сервера: сам сервер их вперёд не ведёт — выравнивает ход к версии сервера, который начинает администратор;
«🔁 Повторить» неудавшегося отката ведёт к выпуску того же хода, даже если вышел новее.

Цена ошибки: шлюз обновлён мимо хода — его неудача парк не возвращает; отставший шлюз не довести ни одной кнопкой, пока
есть выпуск новее; ход выравнивания трогает сервер или не возвращает шлюз; повтор ведёт к выпуску, которого администратор
не видел, и застрявший шлюз запирает парк до замены.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates.model import NOT_READY
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto.errors import ApiError
from tests5.kit import T0

from ._make import NEWER, NEWEST, OLDER, VERSION, Gw, bare, code, release_as, rider, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}
LONG_AGO = T0 - timedelta(hours=1)


def _fleet(make, *gws: Gw, releases=(OLDER, VERSION, NEWER), active: int | None = None):
    u = make(*gws, active=active)
    for tag in releases:
        u.p.gh.add(tag)
    u.api.check()
    return u


def _refused(act) -> tuple[str, str]:
    with pytest.raises(ApiError) as e:
        act()
    return code(e.value)


def _last(u) -> tuple[int, dict]:
    u.st.tick(JOB)
    return u.p.fleet.words("upd")[-1]


def _done(u, slot: int, cmd: dict) -> None:
    upd_ack(u.st, slot, cmd, "done", version=VERSION)
    u.p.fleet.gws[slot].version = VERSION


# ── сам сервер вперёд не ведёт ───────────────────────────────────────────────

@pytest.mark.parametrize("releases", [(OLDER, VERSION), (OLDER, VERSION, NEWER)], ids=["nothing-newer", "newer"])
def test_a_gateway_below_the_server_gets_no_command_and_the_plan_leads_to_the_server(make, releases):
    u = _fleet(make, Gw(1), Gw(2, version=OLDER), releases=releases)
    rider(u.st).opened(2, OLDER)
    for _ in range(3):
        u.st.tick(JOB)
        u.st.clock.shift(hours=7)
    assert u.p.fleet.said == [], "шлюз обновляется мимо хода"
    plan = u.api.plan()
    assert (bare(plan.goal), plan.obstacles, plan.blocked) == (VERSION, [], None)
    assert bare(plan.tag) == (NEWER if NEWER in releases else ""), "о выпуске новее план молчит"


def test_the_run_to_the_server_steps_only_the_gateways_behind_and_leaves_the_server(make):
    u = _fleet(make, Gw(1, version=OLDER), Gw(2), Gw(3, version=OLDER), active=1)
    assert _refused(lambda: u.api.fleet_start("v" + NEWER)) == ("failed", NOT_READY)
    assert u.api.run() is None
    u.api.fleet_start("v" + VERSION)
    for slot in (3, 1):                                    # резервные первыми, активный последним
        got, cmd = _last(u)
        assert (got, bare(cmd["target"]), cmd["why"], cmd["hold"]) == (slot, VERSION, "fleet", True)
        _done(u, got, cmd)
    u.p.host.answer("update.commit", None)
    u.st.tick(JOB)
    assert u.api.run().state == "done"
    assert u.p.fleet.order() == [3, 1] and "update.apply" not in u.p.host.ops()
    assert sorted(s for s, _ in u.p.fleet.words("upd_commit")) == [1, 3]
    assert bare(u.api.plan().goal) == NEWER, "после выравнивания кнопка не ведёт к новому выпуску"


def test_a_failure_returns_the_levelled_ones_and_the_retry_leads_to_the_server_again(make):
    u = _fleet(make, Gw(1, version=OLDER), Gw(2, version=OLDER))
    u.api.fleet_start("v" + VERSION)
    first, cmd = _last(u)
    _done(u, first, cmd)
    second, cmd = _last(u)
    upd_ack(u.st, second, cmd, "failed", version=OLDER, why=FAIL)
    u.st.tick(JOB)
    [(slot, body)] = u.p.fleet.words("upd_revert")
    assert slot == first and bare(body["to"]) == OLDER
    upd_ack(u.st, slot, body, "reverted", version=OLDER)
    u.p.fleet.gws[slot].version = OLDER
    u.st.tick(JOB)
    assert u.api.run().state == "rolled_back" and "update.revert" not in u.p.host.ops()
    assert u.api.fleet_retry() == u.api.run().id
    assert bare(u.api.run().tag) == VERSION


@pytest.mark.parametrize("releases, why", [((OLDER, VERSION), "nothing"), ((OLDER, VERSION, NEWER), "changed")])
def test_a_levelled_fleet_is_not_run_to_the_server_again(make, releases, why):
    u = _fleet(make, Gw(1), releases=releases)
    assert _refused(lambda: u.api.fleet_start("v" + VERSION)) == ("failed", why)


@pytest.mark.parametrize("gw", [Gw(2, version=OLDER, usable=False), Gw(2, version="4.9.0-dev"), Gw(2, version="")],
                         ids=["line", "build", "unknown"])
def test_a_gateway_no_run_can_lead_does_not_turn_the_plan_to_the_server(make, gw):
    assert bare(_fleet(make, Gw(1), gw).api.plan().goal) == NEWER


def test_a_gateway_behind_and_away_is_named_for_the_run_to_the_server(make):
    plan = _fleet(make, Gw(1), Gw(2, version=OLDER, online=False)).api.plan()
    assert bare(plan.goal) == VERSION and [(int(o.slot), o.why) for o in plan.obstacles] == [(2, "offline")]


def test_a_server_release_gone_from_the_list_leaves_the_newest_as_the_goal(make):
    u = _fleet(make, Gw(1, version=OLDER), releases=(OLDER, VERSION + ".1", NEWER))
    plan = u.api.plan()
    assert bare(plan.goal) == NEWER and [o.why for o in plan.obstacles] == ["version"]


# ── вернулся ниже сервера ────────────────────────────────────────────────────

@pytest.mark.parametrize("by", ["answer", "hello"])
def test_a_gateway_returned_below_the_server_is_told_with_both_versions(make, by):
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    u.st.tick(JOB)
    [(_s, body)] = u.p.fleet.words("upd_revert")
    u.p.fleet.gws[1].version = OLDER
    if by == "answer":
        upd_ack(u.st, 1, body, "reverted", version=OLDER)
    rider(u.st).opened(1, OLDER)
    [told] = u.st.events.of("evt_gateway_followed")
    assert u.st.events.of("evt_gateway_revert_failed") == []
    assert (told.variant, told.fields["version"], told.fields["server"]) == ("down", OLDER, VERSION)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd") == [] and bare(u.api.plan().goal) == VERSION


# ── «🔁 Повторить» неудавшегося отката ───────────────────────────────────────

def _failed_back(u, *, tag: str = NEWER) -> None:
    Store(u.st.kernel).put_dict(RUN, {"id": "r1", "tag": "v" + tag, "prev": "v" + VERSION, "state": "rollback_failed",
                                      "steps": [], "undo": 0, "revert_failed": [1], "failed_on": 2, "reason": ""})


def test_the_retry_repeats_the_same_release_though_a_newer_one_is_out(make):
    """Шлюз 1 застрял на выпуске хода: к выпуску новее ход с ним не начать, и повтор к нему запер бы парк."""
    u = _fleet(make, Gw(1, version=NEWER), Gw(2), releases=(VERSION, NEWER, NEWEST))
    _failed_back(u)
    plan = u.api.plan()
    assert (bare(plan.goal), bare(plan.tag), plan.obstacles) == (NEWER, NEWEST, [])
    assert u.api.fleet_retry() and bare(u.api.run().tag) == NEWER
    assert _last(u)[0] == 2


def test_the_retry_of_a_server_left_on_the_release_finishes_that_release_first(make):
    u = _fleet(make, Gw(1, version=NEWER), Gw(2, version=NEWER), releases=(VERSION, NEWER, NEWEST))
    release_as(u.monkeypatch, NEWER)
    u.restart()
    u.st.start()
    u.api.check()
    _failed_back(u)
    u.p.host.answer("update.commit", None)
    assert bare(u.api.plan().goal) == NEWER
    assert u.api.fleet_retry()
    u.st.tick(JOB)
    assert u.api.run().state == "done" and u.p.fleet.words("upd") == []
    assert bare(u.api.plan().goal) == NEWEST


def test_a_release_of_the_failed_run_no_longer_reachable_gives_way_to_the_newest(make):
    u = _fleet(make, Gw(1), releases=(VERSION, NEWER))
    _failed_back(u, tag="5.9.9")
    assert bare(u.api.plan().goal) == NEWER


def test_a_listed_release_of_the_failed_run_behind_an_unread_one_is_no_goal(make):
    """Между сервером и выпуском хода — выпуск без прочитанных сведений: ход к нему откатился бы у ступени сервера."""
    u = _fleet(make, Gw(1), releases=(VERSION, NEWER))
    u.p.gh.add(VERSION + ".1", meta=b"\xff not json")
    u.api.check()
    _failed_back(u)
    assert u.api.plan().goal == ""
