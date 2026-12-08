"""Номер таблицы маршрутизации и служебные таблицы ядра (253 default, 254 main, 255 local).

Цена ошибки: таблица фичи 250 и шлюз в слоте 4 — `ip route replace default dev <линк> table 254`,
маршрут по умолчанию основной таблицы сервера уходит в линк; снятие слота — `ip route flush
table 254`, основная таблица пуста, хост без сети и без SSH-доступа. У шлюза то же даёт
таблица аплинка 254.
"""
from __future__ import annotations

import threading
import time

import pytest

from tests5.core.route import _make
from tests5.core.route._make import MARK
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller


@pytest.fixture()
def ip(core_system):
    _nft, ip = _make.host(core_system, links=(*_make.LINKS, "end0"))
    return ip


POLICY_OPS = [("route.rule_put", {"mark": MARK}), ("route.active_put", {"link": "awggw1"}),
              ("route.slot_put", {"slot": 1, "link": "awggw1", "via": None}),
              ("route.slot_drop", {"slot": 1})]


@pytest.mark.parametrize("table", [223, 240, 250, 253, 254, 255])
@pytest.mark.parametrize("op, kw", POLICY_OPS, ids=[op for op, _ in POLICY_OPS])
def test_a_feature_table_whose_slot_tables_reach_the_kernel_tables_is_invalid_and_touches_nothing(
        core_system, core_as, ip, op, kw, table):
    agent = core_as("agent")
    agent.call("route.policy_state")                     # старт службы хоста — до снимка вызовов
    calls = len(ip.calls())
    err = agent.refused(op, table=table, **kw)
    outcome.assert_refusal(err, "invalid", "range")
    assert err.data.get("path") == "table", err
    assert ip.calls()[calls:] == [], "отказанная правка дошла до ядра"
    assert agent.call("route.policy_state").route is None


def _wait_rule_show(system, within=30.0):
    """Ждать по журналу программ запуска чтения правил — того, что встало за воротами."""
    deadline = time.monotonic() + within
    while not any(c.args[:3] == ("-j", "rule", "show") for c in system.calls("ip")):
        assert time.monotonic() < deadline, "чтение правил не запустилось"
        time.sleep(0.01)


EDIT_OPS = [("route.rule_put", {"mark": MARK}), ("route.active_put", {"link": "awggw1"}),
            ("route.slot_put", {"slot": 1, "link": "awggw1", "via": None})]


@pytest.mark.parametrize("op, kw", EDIT_OPS, ids=[op for op, _ in EDIT_OPS])
def test_a_kernel_table_is_invalid_while_another_edit_holds_the_policy_lock(core_system, core_as, core_dispatcher,
                                                                             ip, op, kw):
    """Негодная таблица — отказ сразу, а не после ожидания замка: `busy` агент повторил бы."""
    agent = core_as("agent")
    agent.call("route.policy_state")
    core_system.program("ip", args=["-j", "rule", "show"], out="[]\n", gate="policy", install=False)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("got", agent.call("route.rule_put", table=100, mark=MARK)))
    t.start()
    try:
        _wait_rule_show(core_system)                      # правка держит замок политики
        err = CoreCaller(core_dispatcher, "agent").refused(op, table=254, **kw)
        outcome.assert_refusal(err, "invalid", "range")
        assert "got" not in box, "правка, державшая замок, кончилась до проверки"
    finally:
        core_system.open_gate("policy")
        t.join(60)
    assert box["got"].changed is True


@pytest.mark.parametrize("table", [222, 256])
def test_tables_next_to_the_kernel_tables_are_taken(core_system, core_as, ip, table):
    agent = core_as("agent")
    assert agent.call("route.rule_put", table=table, mark=MARK).changed is True
    assert agent.call("route.slot_put", table=table, slot=30, link="awggw1", via=None).missed == ()
    assert ip.default_dev(table + 30) == "awggw1"
    assert agent.call("route.slot_drop", table=table, slot=30).changed is True


def test_a_slot_drop_without_an_image_never_flushes_the_main_table(core_system, core_as, ip):
    agent = core_as("agent")
    agent.call("route.policy_state")
    calls = len(ip.calls())
    outcome.assert_refusal(agent.refused("route.slot_drop", table=250, slot=4), "invalid", "range")
    assert not [c for c in ip.calls()[calls:] if "flush" in c], "основная таблица очищена"


@pytest.mark.parametrize("table", [253, 254, 255])
@pytest.mark.parametrize("op", ["route.gw_policy", "route.gw_policy_put"])
def test_a_gateway_policy_in_a_kernel_table_is_invalid_and_touches_nothing(core_gateway, core_system, core_as, ip, op, table):
    agent = core_as("agent")
    agent.call("route.default_route")
    calls = len(ip.calls())
    err = agent.refused(op, table=table, mark=MARK, uplink="end0")
    outcome.assert_refusal(err, "invalid", "range")
    assert err.data.get("path") == "table", err
    assert ip.calls()[calls:] == [], "отказанная политика шлюза дошла до ядра"


@pytest.mark.parametrize("table", [252, 256])
def test_a_gateway_policy_next_to_the_kernel_tables_is_put(core_gateway, core_system, core_as, ip, table):
    agent = core_as("agent")
    got = agent.call("route.gw_policy_put", table=table, mark=MARK, uplink="end0")
    assert (got.rule, got.route) == (True, True), got
    assert ip.default_dev(table) == "end0"
