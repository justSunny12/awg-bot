"""Самопроверка обвязки стенда routing: подставная служба хоста транзита и сеть наружу.

Цена ошибки: зонд подставной службы хоста отвечает «проходит» на любую метку — и тест автопереключения зелёный
при модуле, который не мерит слоты вовсе; источник, которого нет в сценарии, «отвечает» — и тест добора попыток
не видит ни одной неудачи.
"""
from __future__ import annotations

import pytest

from awgbot.core.route import api as route_api
from awgbot.core.route.model import Rule

from ._make import FWMARK, LIST_A, RouteHost, Web


def _route(h: RouteHost):
    return h.host.of("route", route_api.Api)


def test_the_probe_answers_by_the_slot_named_in_the_mark():
    h = RouteHost()
    r = _route(h)
    h.alive = {2}
    assert r.probe((), 4, 1 << 2).ok is True
    assert r.probe((), 4, 1 << 3).ok is False
    assert r.probe((), 4, FWMARK).ok is False, "метка доступа без активного слота прошла"
    r.slot_put(100, 2, "awg-gw2", None)
    r.active_put(100, "awg-gw2")
    assert r.probe((), 4, FWMARK).ok is True


def test_the_sets_and_the_hooks_are_what_was_put():
    h = RouteHost()
    r = _route(h)
    r.src_put("rt_src", ("192.0.2.5",))
    r.dst_ensure("vpn_base")
    r.rules_put((Rule(src="rt_src", dst="vpn_base"),), 1)
    r.hooks_put(("192.0.2.0/24",))
    assert h.addresses() == {"192.0.2.5"} and h.hooks == ("192.0.2.0/24",)
    r.hooks_put(())
    assert h.hooks == ()


def test_a_refused_operation_raises_and_is_logged():
    from awgbot.agent.kernel.host import HostRefused
    h = RouteHost()
    h.refuse("route.domains_put")
    with pytest.raises(HostRefused):
        _route(h).domains_put(())
    assert h.ops() == ["route.domains_put"]


def test_the_web_fails_for_what_is_not_in_the_scenario():
    web = Web()
    body, err, code = web.fetch(LIST_A)
    assert (body, code) == (None, 0) and err, "источник вне сценария «ответил»"
    web.pages[LIST_A] = (200, "a.example.org\n")
    assert web.fetch(LIST_A) == ("a.example.org\n", "", 200) and web.tries(LIST_A) == 2
    web.pages[LIST_A] = (404, "")
    assert web.fetch(LIST_A)[::2] == (None, 404)
    web.down.add(LIST_A)
    assert web.fetch(LIST_A)[::2] == (None, 0)
    web.dns = {"a.example.org": ["203.0.113.5"]}
    assert web.ask("192.0.2.1", "a.example.org", 10) is True and web.ask("192.0.2.1", "b.example.org", 10) is False
    assert web.asked == [("192.0.2.1", "a.example.org"), ("192.0.2.1", "b.example.org")]


def test_a_rule_on_a_missing_set_and_a_dropped_set_under_a_rule_are_invalid():
    from awgbot.agent.kernel.host import HostRefused
    h = RouteHost()
    r = _route(h)
    with pytest.raises(HostRefused):
        r.rules_put((Rule(src="rt_src", dst="vpn_base"),), 1)
    r.src_put("rt_src", ())
    r.dst_ensure("vpn_base")
    r.rules_put((Rule(src="rt_src", dst="vpn_base"),), 1)
    with pytest.raises(HostRefused):
        r.set_del("rt_src")
