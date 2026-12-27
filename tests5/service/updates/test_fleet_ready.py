"""Ход не начинается, пока не все шлюзы в строю: ошибка любого хоста возвращает весь парк, и начинать можно, только когда
каждый шлюз способен дойти до выпуска. Кто мешает и чем — одним суждением в отказе и в плане экрана.

Цена ошибки: ход начат при выключенном шлюзе — парк через четверть часа откатывается целиком, хотя мешающий был виден
заранее; отказ без имени — администратор не знает, какой шлюз чинить; отказ после первой записи — откатившийся ход и
строки догонов уже стёрты; повтор после неудавшегося отката отказан из-за отставших, которых он и ведёт.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.updates.model import NOT_READY, ObstacleWhy
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto.errors import ApiError

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, code, rider, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _fleet(make, *gws: Gw, active: int | None = None):
    u = make(*gws, active=active)
    for tag in (OLDER, VERSION, NEWER):
        u.p.gh.add(tag)
    u.api.check()
    return u


def _refused(u, act) -> list[tuple[int, str, str]]:
    with pytest.raises(ApiError) as e:
        act()
    assert code(e.value) == ("failed", NOT_READY)
    return [(g["slot"], g["why"], g["version"]) for g in e.value.data["gateways"]]


def _planned(u) -> list[tuple[int, str, str]]:
    return [(int(o.slot), o.why, str(o.version)) for o in u.api.plan().obstacles]


def _start(u):
    return u.api.fleet_start("v" + NEWER)


BAD = {
    "line": (Gw(2, usable=False), VERSION), "offline": (Gw(2, online=False), VERSION),
    "build": (Gw(2, version="5.0.0-dev"), "5.0.0-dev"), "version": (Gw(2, version=OLDER), OLDER),
}


@pytest.mark.parametrize("why", sorted(BAD))
def test_one_gateway_out_of_order_keeps_the_run_from_starting_and_is_named(make, why):
    gw, version = BAD[why]
    u = _fleet(make, Gw(1), gw, Gw(3))
    want = [(2, why, version)]
    # с отставшим шлюзом план ведёт к версии сервера, а до неё он не помеха
    assert _planned(u) == ([] if why == "version" else want)
    assert _refused(u, lambda: _start(u)) == want
    assert u.api.run() is None and u.p.fleet.said == [], "после отказа — ни записи хода, ни слова шлюзу"
    assert u.st.events.of("evt_softwareUpdate_fleet_progress") == []


def test_every_obstacle_is_named_at_once_in_slot_order(make):
    u = _fleet(make, Gw(4, online=False), Gw(3, usable=False, online=False), Gw(1), Gw(2, version=OLDER))
    got = _refused(u, lambda: _start(u))
    assert [(s, w) for s, w, _ in got] == [(2, "version"), (3, "line"), (4, "offline")] and got[1:] == _planned(u)


@pytest.mark.parametrize("state, why", [("accepted", "updating"), ("reverting", "returning")])
def test_a_gateway_in_the_middle_of_its_command_is_waited_for(make, state, why):
    u = _fleet(make, Gw(1))
    Store(u.st.kernel).gw_put(1, {"id": "aa", "run": "", "target": "v" + VERSION, "prev": "v" + VERSION, "state": state,
                                  "why": "back" if state == "reverting" else "fleet", "at": u.st.base.clock.moment()})
    assert [w for _, w, _ in _planned(u)] == [why]
    assert [w for _, w, _ in _refused(u, lambda: _start(u))] == [why]


@pytest.mark.parametrize("minutes, held", [(30, True), (31, False)])
def test_a_step_nobody_waits_for_holds_the_repeat_only_for_its_term(make, minutes, held):
    """Откат не удался, пока шлюз 1 вёл свой шаг, и команд нет — судить молчание некому: по сроку ответа с минутой
    вернувшемуся повтор открыт, и новый ход прежней записи не наследует."""
    u = _fleet(make, Gw(1))
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rollback_failed", "steps": [],
                         "undo": 0, "revert_failed": [2], "failed_on": 2, "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "r1", "target": "v" + NEWER, "prev": "v" + VERSION, "state": "accepted",
                     "why": "fleet", "hold": True, "at": u.st.base.clock.moment()})
    u.st.clock.shift(minutes=minutes)
    if held:
        assert _refused(u, u.api.fleet_retry) == [(1, "updating", VERSION)] == _planned(u)
        return
    assert _planned(u) == [] and u.api.fleet_retry()
    assert store.gw(1)["state"] == ""
    u.st.tick(JOB)
    (slot, cmd), = u.p.fleet.words("upd")
    assert slot == 1 and cmd["id"] != "c1"


def test_a_gateway_already_on_the_release_of_the_run_does_not_hold_it(make):
    u = _fleet(make, Gw(1), Gw(2, version=NEWER))
    assert _planned(u) == [] and _start(u)


def test_a_fleet_in_order_or_without_gateways_starts(make):
    for gws in ((), (Gw(1), Gw(2))):
        u = _fleet(make, *gws)
        assert _planned(u) == [] and _start(u)
        assert u.api.plan().obstacles == [], "идущий ход никого не ждёт в плане"


def test_the_repeat_of_a_cancelled_run_is_refused_before_anything_is_written(make):
    u = _fleet(make, Gw(1), Gw(2))
    accept_apply(u.p)
    _start(u)
    u.st.tick(JOB)
    slot, cmd = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, slot, cmd, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    was = u.api.run()
    assert was is not None and was.state == "rolled_back"
    u.p.fleet.gws[2].online = False
    assert _refused(u, u.api.fleet_retry) == [(2, "offline", VERSION)] == _planned(u)
    assert u.api.run() == was, "отказ стёр откатившийся ход"
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)
    assert u.api.fleet_retry()


def test_every_reason_is_one_of_the_contract():
    assert set(BAD) | {"updating", "returning"} == set(get_args(ObstacleWhy))
