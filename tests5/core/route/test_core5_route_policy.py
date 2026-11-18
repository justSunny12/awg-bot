"""Политика маршрутизации транзита: правило фичи (`rule_put`), активный линк (`active_put`),
слоты шлюзов (`slot_put`, `slot_drop`), правило линка пары (`rfpeer_put`) и чтение ядра
(`policy_state`).

Цена ошибки: смена линка, снимающая маркировку хоть на такт, — трафик пользователей к
доменам транзита на это время уходит мимо шлюза; правило слота на чужую таблицу — зонд
резерва идёт не тем путём; линка нет, а образ не принят, — такт его никогда не поставит, и
слот остаётся без маршрута после подъёма линка; отказ программы, ставший отказом всей
правки, — образ не обновлён, и следующая правка спорит со старым.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import PolicyMiss, SlotState

from tests5.core.route import _make
from tests5.core.route._make import MARK, T
from tests5.kit.core import outcome


@pytest.fixture()
def ip(core_system):
    _nft, ip = _make.host(core_system)
    return ip


def test_the_feature_rule_sends_the_mark_to_the_feature_table(core_system, core_as, ip):
    agent = core_as("agent")
    got = agent.call("route.rule_put", table=T, mark=MARK)
    assert got.changed is True and got.missed == (), got
    assert any(m.split("/")[0] == "0x1" and t == str(T) for m, t in ip.fwmark_tables()), ip.rules()
    again = agent.call("route.rule_put", table=T, mark=MARK)
    assert again.changed is False and again.missed == ()
    assert len([r for r in ip.rules() if r.get("table") == str(T) and "fwmark" in r]) == 1, "правило поставлено дважды"


def test_another_table_is_invalid(core_system, core_as, ip):
    agent = core_as("agent")
    agent.call("route.rule_put", table=T, mark=MARK)
    before = ip.rules()
    assert agent.refused("route.active_put", table=T + 1, link="awggw1").name == "invalid"
    assert ip.rules() == before


def test_switching_the_active_link_is_one_edit_and_the_rule_stays(core_system, core_as, ip):
    agent = core_as("agent")
    agent.call("route.rule_put", table=T, mark=MARK)
    assert agent.call("route.active_put", table=T, link="awggw1").missed == ()
    assert ip.default_dev(T) == "awggw1"
    rules_before = ip.rules()
    calls = len(ip.calls())
    assert agent.call("route.active_put", table=T, link="awggw2").changed is True
    assert ip.default_dev(T) == "awggw2"
    assert ip.rules() == rules_before, "смена линка тронула правило маркировки"
    edits = [c for c in ip.calls()[calls:] if " del" in f" {c}" or "flush" in c]
    assert not edits, f"смена линка снимала маршрут или правило: {edits}"


def test_a_slot_gets_its_table_and_its_bit_rule(core_system, core_as, ip):
    agent = core_as("agent")
    got = agent.call("route.slot_put", table=T, slot=1, link="awggw1", via=None)
    assert got.missed == (), got
    assert ip.default_dev(T + 1) == "awggw1"
    assert any(int(m.split("/")[0], 16) == 1 << 1 and t == str(T + 1) for m, t in ip.fwmark_tables()), ip.rules()
    state = agent.call("route.policy_state")
    assert SlotState(1, True, "awggw1") in state.slots, state


def test_a_slot_on_a_non_p2p_link_routes_via_its_gateway(core_system, core_as, ip):
    core_as("agent").call("route.slot_put", table=T, slot=2, link="awglink", via="169.254.77.5")
    [route] = [r for r in ip.table_routes(T + 2) if r["dst"] == "default"]
    assert (route["dev"], route.get("gateway")) == ("awglink", "169.254.77.5"), route


def test_a_slot_without_its_link_is_accepted_and_names_the_missing_route(core_system, core_as, ip):
    got = core_as("agent").call("route.slot_put", table=T, slot=3, link="awggw9", via=None)
    assert got.changed is True, "образ не принят — такт не поставит маршрут, когда линк поднимется"
    assert [(m.part, m.slot, m.why) for m in got.missed] == [("slot_route", 3, "no_link")], got.missed


def test_dropping_a_slot_removes_its_rule_and_clears_its_table(core_system, core_as, ip):
    agent = core_as("agent")
    agent.call("route.slot_put", table=T, slot=1, link="awggw1", via=None)
    got = agent.call("route.slot_drop", table=T, slot=1)
    assert got.changed is True and got.missed == ()
    assert not [r for r in ip.rules() if r.get("table") == str(T + 1)], ip.rules()
    assert not ip.table_routes(T + 1), ip.table_routes(T + 1)
    assert all(s.slot != 1 or (not s.rule and s.route is None) for s in agent.call("route.policy_state").slots)


def test_dropping_a_slot_that_was_not_in_the_image_still_cleans_the_kernel(core_system, core_as, ip):
    # правило слота — по биту слота с маской этого бита (правило без маски — чужое, его не трогают)
    ip.rule(priority=150, src="all", fwmark=hex(1 << 4), fwmask=hex(1 << 4), table=str(T + 4))
    ip.route("default", "awggw1", table=str(T + 4))
    got = core_as("agent").call("route.slot_drop", table=T, slot=4)
    assert got.changed is False, got
    assert not [r for r in ip.rules() if r.get("table") == str(T + 4)] and not ip.table_routes(T + 4)


def test_the_pair_link_rule_comes_and_goes(core_system, core_as, ip):
    agent = core_as("agent")
    got = agent.call("route.rfpeer_put", table=T, peer4="169.254.99.2")
    assert got.changed is True and got.missed == (), "образ политики заводится этим одним правилом"
    assert any(r.get("src") == "169.254.99.2" and r.get("table") == str(T) for r in ip.rules()), ip.rules()
    assert agent.call("route.policy_state").rfpeer == "169.254.99.2"
    assert agent.call("route.rfpeer_put", table=T, peer4=None).changed is True
    assert not any(r.get("src") == "169.254.99.2" for r in ip.rules())
    assert agent.call("route.policy_state").rfpeer is None


def test_a_refusing_program_is_a_missed_part_not_a_refusal(core_system, core_as, ip):
    ip.fail("rule add", err="RTNETLINK answers: Operation not permitted\n")
    got = core_as("agent").call("route.rule_put", table=T, mark=MARK)
    assert got.changed is True, "образ не принят из-за отказа программы — такт не повторит"
    assert [(m.part, m.why) for m in got.missed] == [("rule", "failed")], got.missed
    assert "not permitted" in got.missed[0].text
    assert isinstance(got.missed[0], PolicyMiss)


def test_the_policy_state_without_an_image_is_empty(core_system, core_as, ip):
    got = core_as("agent").call("route.policy_state")
    assert (got.rule, got.route, got.slots, got.rfpeer) == (False, None, (), None), got


def test_the_policy_state_is_the_kernel_s_word(core_system, core_as, ip):
    agent = core_as("agent")
    agent.call("route.rule_put", table=T, mark=MARK)
    agent.call("route.active_put", table=T, link="awggw1")
    ip.unlink("awggw1")
    with ip_routes_dropped(ip, T):
        got = agent.call("route.policy_state")
    assert got.rule is True and got.route is None, got


class ip_routes_dropped:
    """Маршрут таблицы снят мимо службы хоста (линк упал — ядро убирает его маршруты)."""

    def __init__(self, ip, table):
        self.ip, self.table = ip, table

    def __enter__(self):
        from tests5.core.route._ip import _locked
        with _locked(self.ip.state) as w:
            w["routes"].pop(str(self.table), None)
        return self

    def __exit__(self, *exc):
        return False


def test_policy_ops_are_not_the_terminal_s(core_system, core_as, ip):
    outcome.assert_refusal(core_as("cli").refused("route.policy_state"), "denied", "class")
