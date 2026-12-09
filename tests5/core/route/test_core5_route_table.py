"""Таблица транзита: наборы назначений и устройств (`dst_ensure`, `src_put`, `set_del`),
правила маркировки (`rules_put`), рубильник (`hooks_put`), подрезка MSS (`clamp_add`) и
чтения ядра (`state`, `members`).

Цена ошибки: запись набора назначений стирает адреса, накопленные резолвером, — транзит
пользователя до следующего ответа резолвера идёт мимо шлюза; правило на набор не того вида —
метку получает весь трафик устройства; рубильник, снимающий наборы и правила, — после
включения обратно маркировка пуста; та же правка, переставленная в ядро, — лишняя транзакция
на каждом такте; прежняя обвязка (ipset, iptables mangle), которую трогает постоянный модуль,
— снимается и ставится не тем шагом.
"""
from __future__ import annotations

import pytest

from awgbot.core.route import ops as route_ops
from awgbot.core.route.model import Members, Rule, SetSize

from tests5.core.route import _make
from tests5.core.route._make import MARK
from tests5.kit.core import outcome

DEV1, DEV2 = "10.8.1.2", "10.8.1.3"


@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def _sets(core_as, cls="agent"):
    return {s.name: s for s in core_as(cls).call("route.state").sets}


def test_without_anything_the_transit_table_is_not_there(core_system, core_as, k):
    for cls in ("agent", "cli"):
        got = core_as(cls).call("route.state")
        assert (got.table, got.sets, got.rules, got.hooks, got.clamps) == (False, (), 0, (), ()), got


def test_a_destination_set_is_ensured_once_and_its_learned_addresses_stay(core_system, core_as, k):
    agent = core_as("agent")
    assert agent.call("route.dst_ensure", name="vpn_base") is True
    key = _make.transit(k, "vpn_base")
    k.edit_set(key, "vpn_base", ["198.51.100.10", "198.51.100.11"])        # резолвер положил ответы
    before = k.changes()
    assert agent.call("route.dst_ensure", name="vpn_base") is False
    assert k.changes() == before
    assert sorted(k.set_elems(key, "vpn_base")) == ["198.51.100.10", "198.51.100.11"], "накопленное стёрто"
    assert _sets(core_as, "cli")["vpn_base"].learned is True
    assert agent.call("route.sizes", names=("vpn_base",)) == (SetSize("vpn_base", 2),)


def test_a_source_set_takes_its_whole_composition(core_system, core_as, k):
    agent = core_as("agent")
    assert agent.call("route.src_put", name="u_7", addrs=(DEV1, DEV2)) is True
    key = _make.transit(k, "u_7")
    assert sorted(k.set_elems(key, "u_7")) == [DEV1, DEV2]
    assert agent.call("route.src_put", name="u_7", addrs=(DEV2, DEV1)) is False, "тот же состав — другая правка"
    assert agent.call("route.src_put", name="u_7", addrs=(DEV2,)) is True
    assert k.set_elems(key, "u_7") == [DEV2]
    assert _sets(core_as)["u_7"].learned is False
    assert agent.call("route.sizes", names=("u_7",)) == (SetSize("u_7", 1),)
    assert agent.call("route.members", names=("u_7", "nope")) == (Members("u_7", (DEV2,)),)


def test_an_empty_source_set_exists_and_is_empty(core_system, core_as, k):
    assert core_as("agent").call("route.src_put", name="u_8", addrs=()) is True
    assert k.set_elems(_make.transit(k, "u_8"), "u_8") == []


def test_rules_mark_traffic_from_a_device_set_to_a_destination_set(core_system, core_as, k):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    assert agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK) is True
    key = _make.transit(k, "vpn_base")
    rules = [r for c in k.table(key)["chains"].values() for r in c["rules"] if "@u_7" in r and "@vpn_base" in r]
    assert len(rules) == 1 and "mark" in rules[0], rules
    assert agent.call("route.state").rules == 1
    assert agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK) is False


@pytest.mark.parametrize("rule", [Rule("u_7", "nope"), Rule("nope", "vpn_base"), Rule("vpn_base", "u_7")],
                         ids=["no-dst", "no-src", "kinds-swapped"])
def test_a_rule_on_a_missing_set_or_a_set_of_the_wrong_kind_is_invalid(core_system, core_as, k, rule):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    before = k.changes()
    assert agent.refused("route.rules_put", rules=(rule,), mark=MARK).name == "invalid"
    assert k.changes() == before and agent.call("route.state").rules == 0


def test_a_set_with_a_rule_cannot_be_deleted(core_system, core_as, k):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK)
    assert agent.refused("route.set_del", name="u_7").name == "invalid"
    assert "u_7" in _sets(core_as)
    agent.call("route.rules_put", rules=(), mark=MARK)
    assert agent.call("route.set_del", name="u_7") is True
    assert "u_7" not in _sets(core_as)
    assert agent.call("route.set_del", name="u_7") is False, "набора уже нет — нечего и менять"


def test_the_switch_turns_marking_on_and_off_and_keeps_sets_and_rules(core_system, core_as, k):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK)
    assert agent.call("route.hooks_put", subnets=("10.8.1.0/24",)) is True
    assert agent.call("route.state").hooks == ("10.8.1.0/24",)
    assert agent.call("route.hooks_put", subnets=("10.8.1.0/24",)) is False
    assert agent.call("route.hooks_put", subnets=()) is True
    got = agent.call("route.state")
    assert got.hooks == () and got.rules == 1 and {"u_7", "vpn_base"} <= {s.name for s in got.sets}, got


def test_the_mss_clamp_is_added_once_per_link(core_system, core_as, k):
    agent = core_as("agent")
    assert agent.call("route.clamp_add", link="awggw1") is True
    assert agent.call("route.clamp_add", link="awggw1") is False
    assert agent.call("route.clamp_add", link="awggw2") is True
    assert sorted(agent.call("route.state").clamps) == ["awggw1", "awggw2"]


@pytest.mark.parametrize("bad", ["vpn base", "vpn;flush", "-x", "a" * 32, ""])
def test_a_set_name_out_of_shape_is_invalid_before_the_kernel(core_system, core_as, k, bad):
    err = core_as("agent").refused("route.dst_ensure", name=bad)
    assert err.name == "invalid", err
    assert k.changes() == 0


@pytest.mark.parametrize("bad", ["10.8.1.300", "2001:db8::1", "10.8.1.2/32"])
def test_a_device_address_out_of_shape_is_invalid(core_system, core_as, k, bad):
    assert core_as("agent").refused("route.src_put", name="u_7", addrs=(bad,)).name == "invalid"
    assert k.changes() == 0


def test_a_kernel_refusal_is_failed_and_the_next_call_tries_again(core_system, core_as, k):
    agent = core_as("agent")
    k.fail("load")
    assert agent.refused("route.src_put", name="u_7", addrs=(DEV1,)).name == "failed"
    k.heal()
    assert agent.call("route.src_put", name="u_7", addrs=(DEV1,)) is True


def test_a_kernel_that_cannot_be_read_is_failed_not_no_table(core_system, core_as, k):
    core_as("agent").call("route.dst_ensure", name="vpn_base")
    k.fail("list")
    assert core_as("cli").refused("route.state").name == "failed"


def test_after_a_reboot_and_a_restart_the_image_is_back_in_the_kernel(core_system, core_env, core_as, k):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK)
    agent.call("route.hooks_put", subnets=("10.8.1.0/24",))
    k.reboot()
    lazy, again = _make.restarted(core_env)
    try:
        got = again.call("route.state")
        assert got.table is True and got.rules == 1 and got.hooks == ("10.8.1.0/24",), got
        assert again.call("route.members", names=("u_7",)) == (Members("u_7", (DEV1,)),)
    finally:
        lazy.close()


def test_the_transit_never_touches_ipset_or_iptables(core_system, core_as, k):
    """Наборы ipset и цепочки mangle 4.2.x снимает шаг S8 переходного пакета, когда таблица
    транзита стоит; постоянный модуль их не читает и не правит."""
    core_system.program("ipset", out="vpn_base\n")
    core_system.program("iptables", out="-P PREROUTING ACCEPT\n-A PREROUTING -s 10.8.1.0/24 -j AWGBOT_RT\n")
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK)
    agent.call("route.hooks_put", subnets=("10.8.1.0/24",))
    agent.call("route.clamp_add", link="awggw1")
    agent.call("route.state")
    agent.call("route.set_del", name="u_9")
    assert core_system.calls("ipset") == [] and core_system.calls("iptables") == [], \
        [c.argv for c in core_system.calls() if c.prog in ("ipset", "iptables")]
    outcome.check_answer("route.state", agent.call("route.state"))


@pytest.mark.parametrize("op, kwargs", [("route.dst_ensure", {"name": "vpn_c"}),
                                        ("route.src_put", {"name": "u_9", "addrs": (DEV1,)})])
def test_a_new_set_over_the_limit_is_refused_by_either_writer(core_system, core_as, k, monkeypatch, op, kwargs):
    """Предел наборов — общий у наборов назначений и устройств: новый набор сверх него — отказ `limit{sets}`
    у обеих операций (стенд вызова сверяет, что договор операции этот код называет)."""
    monkeypatch.setattr(route_ops, "SETS", 2)
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_a")
    agent.call("route.src_put", name="u_1", addrs=(DEV2,))
    err = agent.refused(op, **kwargs)
    outcome.assert_refusal(err, "limit", "sets")
    assert set(_sets(core_as)) == {"vpn_a", "u_1"}


@pytest.mark.parametrize("op, kwargs", [("route.dst_ensure", {"name": "u_7"}),
                                        ("route.src_put", {"name": "vpn_base", "addrs": (DEV1,)})])
def test_turning_a_set_a_rule_needs_into_the_other_kind_is_refused(core_system, core_as, k, op, kwargs):
    """Набор, на который ссылается правило, сменой вида оставил бы правило без набора своего вида — отказ
    `invalid{set}` у обеих операций, наборы и правило прежние."""
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.src_put", name="u_7", addrs=(DEV2,))
    agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK)
    err = agent.refused(op, **kwargs)
    outcome.assert_refusal(err, "invalid", "set")
    got = _sets(core_as)
    assert set(got) == {"vpn_base", "u_7"} and got["vpn_base"].learned is True and got["u_7"].learned is False
