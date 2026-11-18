"""Диагностика тракта `routing.doctor`: проверки снизу вверх, каждая — успехом и отказом; служба хоста не ответила
— «не узнать», и список на этом кончается.

Цена ошибки: проверка зелёная при снятом правиле метки — администратор чинит шлюз, а метка никуда не ведёт;
протухшее рукопожатие называется «линк поднят» — внимание уезжает на шлюз; отказ службы хоста называется
«сломано»; диагностика сама ставит обвязку и потому не находит её отсутствия; команда `awg-bot routing doctor`
пропадает вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing.model import DOCTOR_PAUSE_S, DOCTOR_SLOW_MS, DOCTOR_STALE_S, DOCTOR_TARGET
from awgbot.core.fw.model import ACCT_PAIR_RULES, ACCT_RULES, AcctImage

from ._make import ON, World, slot

ORDER = ["link", "selfcheck", "handshake", "table_route", "rule", "clamp", "probe", "hook", "set", "acct"]   # набор
# общего списка на месте — его отсутствия не называют (`base_set` — только `warn`), он сам — первым `set`


def _acct(up: int, dn: int, rules: int = ACCT_RULES) -> AcctImage:
    return AcctImage(handle=1, rules=rules, counters={"rf_up": up, "rf_dn": dn, "d5_up": 1, "d5_dn": 1, "d6_up": 2,
                                                      "d6_dn": 2}, up={}, dn={})


def _ready(make) -> World:
    """Всё на месте: обвязка, линк, политика (поставил такт живости), рубильник, наборы, учёт."""
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)], base_link="awg-gw")
    w.route.alive = {1}
    w.admin(1)
    w.run_start()
    for _ in range(3):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    w.tick("routing.sync")
    w.route.clamps.add("awg-gw")
    w.route.dst_count["vpn_base"] = 12
    w.peers.reset("live_addrs").answer("live_addrs", ["198.51.100.1/30"])
    w.route.acct = _acct(1000, 3000)
    w.on_nap = lambda: setattr(w.route, "acct", _acct(1500, 3500))
    return w


def _run(w: World) -> dict[str, tuple[str, str | None, dict, dict]]:
    with w.as_(1):
        got = w.rt.doctor()
    return {c.code: (c.outcome, c.why, dict(c.nums), dict(c.names)) for c in got.checks}


def _codes(w: World) -> list[str]:
    with w.as_(1):
        return [c.code for c in w.rt.doctor().checks]


def test_all_layers_in_order_and_all_ok(make):
    w = _ready(make)
    assert _codes(w) == ORDER
    got = _run(w)
    assert {k: v[0] for k, v in got.items()} == dict.fromkeys(ORDER, "ok")
    assert got["link"][3] == {"link": "awg-gw"}
    assert got["handshake"][2] == {"age": 0} and got["handshake"][3] == {"peer": "198.51.100.2"}
    assert got["table_route"][3] == {"link": "awg-gw1"} and got["rule"][2]["mark"] == 1
    assert got["probe"][2] == {"ms": 20} and got["probe"][3] == {"target": DOCTOR_TARGET}
    assert got["set"][2:] == ({"count": 12}, {"set": "vpn_base"})


def test_the_doctor_changes_nothing_on_the_host(make):
    """Измеритель, который чинит измеряемое, — не измеритель: ни политики, ни наборов, ни рубильника."""
    w = _ready(make)
    w.route.journal.clear()
    _run(w)
    writes = [op for op in w.route.ops() if op.endswith("_put") or op in ("route.dst_ensure", "route.set_del",
                                                                         "route.clamp_add", "route.slot_drop")]
    assert writes == [], f"диагностика правила хост: {writes}"


def test_without_the_link_of_the_slots_the_function_sleeps(make):
    w = make(settings=dict(ON), base_link=None)
    assert _run(w) == {"link": ("warn", "asleep", {}, {})}


def test_a_failed_selfcheck_names_the_layer_and_stops(make):
    w = _ready(make)
    w.nat.reset("covers").answer("covers", False)
    assert _codes(w) == ["link", "selfcheck"]
    assert _run(w)["selfcheck"] == ("fail", "selfcheck", {}, {"layer": "no_nat", "net": "192.0.2.0/24"})


@pytest.mark.parametrize(("age", "outcome", "why"), [(None, "fail", "no_peer"), (DOCTOR_STALE_S + 1, "fail", "stale"),
                                                     (DOCTOR_STALE_S, "ok", None)])
def test_the_handshake_of_the_link(make, age, outcome, why):
    w = _ready(make)
    w.link_shake = age
    got = _run(w)["handshake"]
    assert got[:2] == (outcome, why)
    assert got[2] == ({} if age is None else {"age": age})


def test_a_missing_route_of_the_table(make):
    w = _ready(make)
    w.route.route = None
    assert _run(w)["table_route"][:2] == ("fail", "missing")


def test_a_missing_rule_of_the_mark(make):
    w = _ready(make)
    w.route.rule = False
    assert _run(w)["rule"][:2] == ("fail", "missing")


def test_a_missing_clamp(make):
    w = _ready(make)
    w.route.clamps.clear()
    assert _run(w)["clamp"] == ("fail", "missing", {}, {"link": "awg-gw"})


def test_a_slow_probe_is_a_warning(make):
    w = _ready(make)
    w.route.ms = DOCTOR_SLOW_MS + 1
    assert _run(w)["probe"][:3] == ("warn", "slow", {"ms": DOCTOR_SLOW_MS + 1})


def test_a_gateway_that_answers_without_a_way_out_is_path_and_names_the_source(make):
    w = _ready(make)
    w.route.alive = set()
    assert _run(w)["probe"] == ("fail", "path", {}, {"target": DOCTOR_TARGET, "source": "198.51.100.1"})


def test_a_silent_gateway_is_down(make):
    w = _ready(make)
    w.route.alive = set()
    w.link_shake = None
    assert _run(w)["probe"][:2] == ("fail", "down")


def test_without_the_policy_the_probe_is_not_blamed_on_the_gateway(make):
    w = _ready(make)
    w.route.alive = set()
    w.route.rule = False
    assert _run(w)["probe"][:2] == ("warn", "no_policy")


def test_a_dropped_hook_is_a_warning(make):
    w = _ready(make)
    w.route.hooks = ()
    assert _run(w)["hook"][:2] == ("warn", "off")


def test_a_missing_base_set_and_an_empty_set(make):
    w = _ready(make)
    w.route.dst.discard("vpn_base")
    w.route.dst.add("vpn_u7")
    got = _run(w)
    assert got["base_set"] == ("warn", "missing", {}, {"set": "vpn_base"})
    assert got["set"] == ("warn", "empty", {"count": 0}, {"set": "vpn_u7"})


def test_the_accounting_reads_twice_with_a_pause_and_tells_the_growth(make):
    w = _ready(make)
    got = _run(w)["acct"]
    assert got[:2] == ("ok", None)
    assert got[2] == {"devices": 2, "up": 1000, "down": 3000, "rules": ACCT_RULES, "want": ACCT_RULES,
                      "want_pair": ACCT_RULES + ACCT_PAIR_RULES, "grown": 1000}
    assert w.naps == [float(DOCTOR_PAUSE_S)]


def test_the_accounting_of_a_pair_counts_as_whole(make):
    w = _ready(make)
    w.route.acct = _acct(1, 1, ACCT_RULES + ACCT_PAIR_RULES)
    w.on_nap = None
    got = _run(w)["acct"]
    assert got[:2] == ("ok", None) and got[2]["grown"] == 0


def test_no_accounting_table_and_a_short_chain_are_warnings(make):
    w = _ready(make)
    w.route.acct, w.on_nap = None, None
    assert _run(w)["acct"][:2] == ("warn", "no_table")
    w.route.acct = _acct(1, 1, ACCT_RULES - 1)
    assert _run(w)["acct"][:2] == ("warn", "rules")


def test_a_second_accounting_read_that_failed_has_no_growth(make):
    w = _ready(make)
    w.on_nap = lambda: w.route.refuse("fw.acct_get")
    got = _run(w)["acct"]
    assert got[0] == "ok" and "grown" not in got[2]


def test_a_refusal_of_the_host_is_unknown_and_stops(make):
    """«Не узнать» — не «сломано»: проверка `unknown` с операцией и кодом отказа, дальше не идём."""
    w = _ready(make)
    w.route.refuse("route.policy_state", "unavailable", "connect")
    assert _codes(w) == ["link", "selfcheck", "handshake", "table_route"]
    assert _run(w)["table_route"] == ("unknown", "core", {}, {"op": "route.policy_state", "code": "unavailable"})


def test_an_unread_accounting_table_is_unknown(make):
    w = _ready(make)
    w.route.refuse("fw.acct_get")
    assert _run(w)["acct"] == ("unknown", "core", {}, {"op": "fw.acct_get", "code": "failed"})


def test_the_doctor_is_a_long_read_of_the_admin_on_every_role_with_the_module(make):
    """Правило — `test_routing_rules.py` (чтение администратора, чат и терминал); здесь — класс времени (зонд с
    двумя попытками и пауза учёта не укладываются в чтение) и роли."""
    from awgbot.agent.routing import api as routing_api
    from awgbot.common.timeouts import CLASS_MS
    from awgbot.proto.ops import kind_of, time_ms
    assert kind_of(routing_api.Api.doctor) == "read" and time_ms(routing_api.Api.doctor) == CLASS_MS["apply"]
    assert "doctor" in routing_api.SERVED["server"] and "doctor" in routing_api.SERVED["guest"]
