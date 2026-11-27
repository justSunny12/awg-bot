"""Значения обвязки хоста со стороны агента: адреса DNS — основного интерфейса и любого семейства, период
поддержания связи не по форме — ритм по умолчанию, «основного интерфейса нет» — раз на пропажу.

Цена ошибки: отказ «Развернуть» из-за правленой руками настройки; журнал, засыпанный одной строкой каждый такт.
"""
from __future__ import annotations

import logging

from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver.model import Dns
from tests5.people.devices._make import MAIN

from ._make import SUBNET


def _host_puts(w):
    return [args["params"] for op, args in w.route.journal if op == "route.host_put"]


def test_a_keepalive_out_of_shape_deploys_with_the_default_rhythm(make):
    w = make()
    w.keepalive = "25-35;x"
    with w.as_(1):
        w.rt.provision()
    (args,) = [a for op, a in w.route.journal if op == "route.provision"]
    assert args == {"keepalive": "25-35"}, args


def test_the_dns_addresses_are_those_of_the_main_interface_of_either_family(make):
    w = make()
    w.dns = Dns(dns1="192.0.2.53", dns2="2001:db8::53")
    w.run_start()
    p = _host_puts(w)[-1]
    assert (str(p.dns1), str(p.dns2)) == ("192.0.2.53", "2001:db8::53"), p


def _warns(caplog) -> int:
    return len([r for r in caplog.records if r.levelno == logging.WARNING and r.name == "awgbot.agent.routing"])


def test_a_missing_main_interface_is_said_once_per_loss(make, caplog):
    w = make()
    w.ifaces = []
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.routing"):
        w.run_start()
        w.tick("routing.host")
        first = _warns(caplog)
        w.tick("routing.host")
        assert _warns(caplog) == first >= 1
        w.ifaces = [Iface(name=MAIN, role="main", subnet=SUBNET, port=51820, declared=None)]
        w.tick("routing.host")
        assert _host_puts(w), "интерфейс вернулся — значения не отправлены"
        w.ifaces = []
        w.tick("routing.host")
        assert _warns(caplog) == first + 1
