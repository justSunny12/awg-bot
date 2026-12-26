"""Маршрут таблицы фичи «нет» (`active_put(table, None)`): шлюзов не осталось.

Цена ошибки: образ ведёт маршрут в линк ушедшего шлюза — такт службы хоста каждую минуту навсегда ставит его
заново и выясняет, есть ли линк (лишние запуски `ip`); снятие отсутствующего маршрута — отказ, и агент повторял
бы его каждым тактом; «нет маршрута» на хосте без политики заводит образ — такт начинает читать ядро впустую;
правило метки уходит вместе с маршрутом — а оно постоянная обвязка, как в 4.2.0: снятие маршрута его не трогает.
"""
from __future__ import annotations

import pytest

from tests5.core.route import _make
from tests5.core.route._make import MARK, T
from tests5.core.route.test_core5_route_policy import ip_routes_dropped


@pytest.fixture()
def ip(core_system):
    _nft, ip = _make.host(core_system)
    return ip


def _routed(core_as, link="awggw1"):
    agent = core_as("agent")
    agent.call("route.rule_put", table=T, mark=MARK)
    agent.call("route.active_put", table=T, link=link)
    return agent


def _tick_calls(ip, core_tick):
    before = len(ip.calls())
    core_tick()
    return ip.calls()[before:]


def test_the_tick_stops_asking_about_the_feature_table_once_the_route_is_none(core_system, core_as, core_tick, ip):
    agent = _routed(core_as)
    ip.unlink("awggw1")                                     # линк ушедшего шлюза снят — ядро убрало его маршрут
    with ip_routes_dropped(ip, T):
        idle = _tick_calls(ip, core_tick)
        assert [c for c in idle if "route" in c or "link" in c], "замер «до»: такт не трогал таблицу фичи"
        got = agent.call("route.active_put", table=T, link=None)
        assert got.changed is True and got.missed == (), got
        quiet = _tick_calls(ip, core_tick)
    assert not [c for c in quiet if "route" in c or "link" in c], quiet
    assert len(quiet) < len(idle), (idle, quiet)


def test_none_takes_the_standing_route_and_keeps_the_mark_rule(core_system, core_as, ip):
    agent = _routed(core_as)
    assert ip.default_dev(T) == "awggw1"
    rules = ip.rules()
    got = agent.call("route.active_put", table=T, link=None)
    assert got.changed is True and got.missed == (), got
    assert ip.default_dev(T) is None
    assert ip.rules() == rules, "правило метки снято вместе с маршрутом"
    state = agent.call("route.policy_state")
    assert (state.rule, state.route) == (True, None), state


def test_a_route_already_gone_is_not_deleted_again(core_system, core_as, ip):
    agent = _routed(core_as)
    ip.unlink("awggw1")
    with ip_routes_dropped(ip, T):
        before = len(ip.calls())
        got = agent.call("route.active_put", table=T, link=None)
    assert got.changed is True and got.missed == (), "снятие отсутствующего маршрута — отказ, агент повторял бы его"
    assert not [c for c in ip.calls()[before:] if " del" in f" {c}"], ip.calls()[before:]


def test_none_again_leaves_the_image_and_still_cleans_the_kernel(core_system, core_as, ip):
    agent = _routed(core_as)
    agent.call("route.active_put", table=T, link=None)
    ip.route("default", "awggw1", table=str(T))             # маршрут вернули мимо службы хоста
    again = agent.call("route.active_put", table=T, link=None)
    assert again.changed is False and again.missed == (), again
    assert ip.default_dev(T) is None


def test_none_without_an_image_starts_no_policy(core_system, core_as, core_tick, ip):
    agent = core_as("agent")
    got = agent.call("route.active_put", table=T, link=None)
    assert got.changed is False and got.missed == (), got
    state = agent.call("route.policy_state")
    assert (state.rule, state.route, state.slots) == (False, None, ()), "образ политики заведён снятием"
    assert not [c for c in _tick_calls(ip, core_tick) if "rule" in c], "такт читает ядро о политике, которой нет"


def test_a_failed_delete_is_missed_and_the_repeat_finishes_it(core_system, core_as, ip):
    agent = _routed(core_as)
    ip.fail("route del")
    got = agent.call("route.active_put", table=T, link=None)
    assert got.changed is True, "образ не принят из-за отказа программы"
    assert [(m.part, m.slot, m.why) for m in got.missed] == [("route", None, "failed")], got.missed
    ip.heal()
    again = agent.call("route.active_put", table=T, link=None)
    assert again.changed is False and again.missed == (), again
    assert ip.default_dev(T) is None


def test_a_link_after_none_routes_again(core_system, core_as, core_tick, ip):
    agent = _routed(core_as)
    agent.call("route.active_put", table=T, link=None)
    got = agent.call("route.active_put", table=T, link="awggw2")
    assert got.changed is True and got.missed == (), got
    assert ip.default_dev(T) == "awggw2"


def test_none_for_another_table_moves_the_image_and_leaves_no_route(core_system, core_as, ip):
    """Номер таблицы сменили в настройках: «маршрута нет» переносит образ, маршрута нет ни в прежней таблице, ни в
    новой, правило метки — на новой."""
    agent = _routed(core_as)
    got = agent.call("route.active_put", table=T + 1, link=None)
    assert got.missed == (), got
    assert (ip.default_dev(T), ip.default_dev(T + 1)) == (None, None), "маршрут остался"
    assert [t for _m, t in ip.fwmark_tables()] == [str(T + 1)], ip.rules()


def test_none_for_a_table_reaching_the_kernel_tables_touches_nothing(core_system, core_as, ip):
    before = len(ip.calls())
    refusal = core_as("agent").refused("route.active_put", table=250, link=None)
    assert (refusal.name, (refusal.data or {}).get("why")) == ("invalid", "range"), refusal
    assert ip.calls()[before:] == []
