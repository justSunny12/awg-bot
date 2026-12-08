"""Чтения `route` о маршрутах хоста и проверки наружу: маршрут по умолчанию
(`default_route`, `default_devs`), локальные сети интерфейса (`link_routes`,
`link_routes6`), политика шлюза (`gw_policy`, `gw_policy_put`), пинг, зонд, факты обвязки.

Цена ошибки: «ядро не ответило», прочитанное как «внешних интерфейсов нет», — таблица
файервола собирается без маскарада наружу; префикс IPv6 с `via` (чужая сеть за роутером),
попавший в `lan6`, — фильтр входа шлюза считает её локальной и пускает к sshd; маршрут по
умолчанию или мультикаст в `lan6` — фильтр IPv6 открыт всем; пропавший префикс сегмента
после смены DHCPv6 — локальная сеть шлюза теряет SSH; повторы в ответе — лишние элементы
набора; политика шлюза, «поставленная» поверх стоящей, — второе правило в ядре.
"""
from __future__ import annotations

import importlib

import socket

import pytest

from awgbot.core.route.model import DefaultRoute, GwPolicy, Probe, ProbeTarget, SubnetRoute

from tests5.core.route import _make
from tests5.core.route._make import DNSMASQ_NFTSET, MARK, T
from tests5.kit.core import outcome


def name_role(op: str) -> str:
    """Роль хоста, у службы хоста которой операция есть (у обеих — сервер)."""
    module, _, name = op.partition(".")
    return "server" if name in importlib.import_module(f"awgbot.core.{module}.api").SERVED["server"] else "gateway"



@pytest.fixture()
def ip(core_system):
    _nft, ip = _make.host(core_system, links=("eth0", "end0", "awg0", "awggw1", "awglink"))
    return ip


# ── маршрут по умолчанию ─────────────────────────────────────────────────────
def test_the_default_route_with_its_ipv4_gateway(core_gateway, core_system, core_as, ip):
    ip.route("default", "eth0", via="192.0.2.1", protocol="dhcp")
    assert core_as("agent").call("route.default_route") == DefaultRoute(True, "eth0", "192.0.2.1")


def test_a_default_route_without_an_ipv4_gateway_has_no_via(core_gateway, core_system, core_as, ip):
    ip.route("default", "awg0", scope="link")
    assert core_as("agent").call("route.default_route") == DefaultRoute(True, "awg0", None)


def test_no_default_route_is_absent(core_gateway, core_system, core_as, ip):
    assert core_as("agent").call("route.default_route") == DefaultRoute(False, None, None)


@pytest.mark.parametrize("op", ["route.default_route", "route.default_devs", "route.link_routes6"])
def test_a_kernel_that_does_not_answer_is_failed_not_empty(request, core_system, core_as, ip, op):
    if name_role(op) == "gateway":
        request.getfixturevalue("core_gateway")
    ip.fail("route", code=2, err="RTNETLINK answers: Permission denied\n")
    args = {"dev": "end0"} if op == "route.link_routes6" else {}
    assert core_as("agent").refused(op, **args).name == "failed"


def test_default_devices_come_in_kernel_order_without_repeats(core_system, core_as, ip):
    ip.route("default", "eth0", via="192.0.2.1")
    ip.route("default", "end0", via="198.51.100.1", metric=200)
    ip.route("default", "eth0", via="192.0.2.254", metric=300)
    assert core_as("agent").call("route.default_devs") == ("eth0", "end0")


def test_default_devices_of_a_multipath_route_include_every_hop(core_system, core_as, ip):
    ip.route("default", "eth0", nexthops=[{"gateway": "192.0.2.1", "dev": "eth0"},
                                          {"gateway": "198.51.100.1", "dev": "end0"}])
    assert set(core_as("agent").call("route.default_devs")) == {"eth0", "end0"}


def test_without_default_routes_the_devices_are_empty(core_system, core_as, ip):
    assert core_as("agent").call("route.default_devs") == ()


# ── локальные сети интерфейса ────────────────────────────────────────────────
def test_link_routes_are_the_ipv4_scope_link_subnets_without_repeats(core_gateway, core_system, core_as, ip):
    ip.route("192.168.68.0/24", "end0", scope="link", protocol="kernel")
    ip.route("192.168.68.0/24", "end0", scope="link", protocol="dhcp")
    ip.route("10.20.0.0/16", "end0", scope="link")
    ip.route("172.16.5.0/24", "end0", via="192.168.68.1")
    ip.route("192.0.2.0/24", "eth0", scope="link")
    got = core_as("agent").call("route.link_routes", dev="end0")
    assert sorted(got) == ["10.20.0.0/16", "192.168.68.0/24"], got


def test_link_routes_of_a_missing_interface_are_empty(core_gateway, core_system, core_as, ip):
    assert core_as("agent").call("route.link_routes", dev="wlan9") == ()


def test_link_routes6_are_the_segment_prefixes_without_via_default_or_multicast(core_gateway, core_system, core_as, ip):
    ip.route("2001:db8:68::/64", "end0", six=True, protocol="ra")
    ip.route("2001:db8:68::/64", "end0", six=True, protocol="kernel")
    ip.route("fd00:68::/64", "end0", six=True, protocol="ra")
    ip.route("fe80::/64", "end0", six=True, protocol="kernel")
    ip.route("2001:db8:99::/48", "end0", six=True, via="fe80::1")
    ip.route("default", "end0", six=True, via="fe80::1", protocol="ra")
    ip.route("ff00::/8", "end0", six=True, table="local")
    ip.route("ff00::/8", "end0", six=True)
    ip.route("2001:db8:77::/64", "eth0", six=True)
    got = core_as("agent").call("route.link_routes6", dev="end0")
    assert sorted(got) == ["2001:db8:68::/64", "fd00:68::/64", "fe80::/64"], got


@pytest.mark.parametrize("dev", ["wlan9", "awg0"], ids=["no-interface", "no-ipv6"])
def test_link_routes6_without_the_interface_or_its_ipv6_are_empty(core_gateway, core_system, core_as, ip, dev):
    ip.route("10.8.1.0/24", "awg0", scope="link")
    assert core_as("agent").call("route.link_routes6", dev=dev) == ()


# ── политика шлюза ───────────────────────────────────────────────────────────
def test_the_gateway_policy_of_the_generator_is_seen_with_any_mark_mask(core_gateway, core_system, core_as, ip):
    ip.rule(priority=100, src="all", fwmark="0x1", table=str(T))
    ip.route("default", "end0", table=str(T))
    assert core_as("agent").call("route.gw_policy", table=T, mark=MARK, uplink="end0") == GwPolicy(True, True)
    assert core_as("agent").call("route.gw_policy", table=T, mark=MARK, uplink="awg0") == GwPolicy(True, False)


def test_a_missing_gateway_policy_is_put_and_says_what_it_put(core_gateway, core_system, core_as, ip):
    agent = core_as("agent")
    assert agent.call("route.gw_policy", table=T, mark=MARK, uplink="end0") == GwPolicy(False, False)
    assert agent.call("route.gw_policy_put", table=T, mark=MARK, uplink="end0") == GwPolicy(True, True)
    assert ip.default_dev(T) == "end0"
    assert agent.call("route.gw_policy_put", table=T, mark=MARK, uplink="end0") == GwPolicy(False, False)
    assert len([r for r in ip.rules() if r.get("table") == str(T)]) == 1, "правило поставлено поверх стоящего"


def test_what_did_not_get_put_is_not_a_refusal(core_gateway, core_system, core_as, ip):
    ip.fail("rule add", err="RTNETLINK answers: Operation not permitted\n")
    got = core_as("agent").call("route.gw_policy_put", table=T, mark=MARK, uplink="end0")
    assert got == GwPolicy(False, True), got


# ── пинг, зонд, факты ────────────────────────────────────────────────────────
PING = ("PING 10.99.99.2 (10.99.99.2) 56(84) bytes of data.\n"
        "64 bytes from 10.99.99.2: icmp_seq=1 ttl=64 time=31.2 ms\n"
        "64 bytes from 10.99.99.2: icmp_seq=2 ttl=64 time=12.0 ms\n"
        "64 bytes from 10.99.99.2: icmp_seq=3 ttl=64 time=18.9 ms\n")


def test_ping_answers_the_median_rtt(core_system, core_as, ip):
    core_system.program("ping", out=PING)
    assert core_as("agent").call("route.ping", addr="10.99.99.2", count=3, timeout=2) in (18, 19)


def test_ping_without_replies_is_none(core_system, core_as, ip):
    core_system.program("ping", out="PING 10.99.99.2 (10.99.99.2) 56(84) bytes of data.\n", code=1)
    assert core_as("agent").call("route.ping", addr="10.99.99.2", count=3, timeout=2) is None


def test_a_probe_to_a_closed_port_does_not_pass(core_system, core_as, ip):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    got = core_as("agent").call("route.probe", targets=(ProbeTarget("127.0.0.1", port),), timeout=1, mark=MARK)
    assert got == Probe(False, None), got


def test_a_probe_to_a_name_the_resolver_never_answers_ends_within_its_term(core_system, core_as, ip, monkeypatch):
    """Резолвер системы своего срока не знает: зонд с именем цели ждёт разрешения не дольше
    срока попытки (≤ 10 с), а не до ответа сервера имён."""
    import threading
    stuck = threading.Event()
    asked = threading.Event()

    def never(*_args, **_kwargs):
        asked.set()
        stuck.wait(60)
        raise socket.gaierror("DUMMY: сервер имён не ответил")

    monkeypatch.setattr(socket, "getaddrinfo", never)
    got: list[object] = []
    caller = core_as("agent")
    caller.hello()
    t = threading.Thread(target=lambda: got.append(caller.call(
        "route.probe", targets=(ProbeTarget("probe.example.org", 443),), timeout=1, mark=MARK)), daemon=True)
    try:
        t.start()
        assert asked.wait(10), "имя цели не разрешалось"
        t.join(5)
        assert not t.is_alive(), "зонд ждёт резолвер сверх своего срока"
    finally:
        stuck.set()
        t.join(10)
    assert got == [Probe(False, None)], got


def test_facts_name_the_binding_as_the_host_sees_it(core_system, core_as, ip):
    core_system.program("dnsmasq", out=DNSMASQ_NFTSET, has=["--version"])
    core_system.program("systemctl", out="UNIT FILE STATE PRESET\ndnsmasq.service enabled enabled\n\n"
                                         "1 unit files listed.\n", has=["list-unit-files"])
    ip.route("10.8.1.0/24", "awg0", scope="link", protocol="kernel")
    got = core_as("agent").call("route.facts", link="awggw1", subnets=("10.8.1.0/24", "10.8.2.0/24"))
    assert (got.ip, got.dnsmasq, got.nftset, got.resolver_unit, got.link) == (True, True, True, True, True), got
    assert "2.90" in got.dnsmasq_version
    assert [s.present for s in got.subnets] == [True, False], got.subnets
    assert got.subnets[0].dev == "awg0" and isinstance(got.subnets[1], SubnetRoute)


def test_facts_without_a_link_question_say_none_and_without_dnsmasq_say_no(core_system, core_as, ip):
    core_system.uninstall("dnsmasq")
    got = core_as("agent").call("route.facts", link=None, subnets=())
    assert got.link is None and got.dnsmasq is False and got.subnets == (), got


def test_facts_of_a_missing_link_say_it_is_not_there(core_system, core_as, ip):
    got = core_as("agent").call("route.facts", link="awggw7", subnets=())
    assert got.link is False, got


def test_gateway_and_host_route_reads_are_not_the_terminal_s(core_gateway, core_system, core_as, ip):
    outcome.assert_refusal(core_as("cli").refused("route.link_routes6", dev="end0"), "denied", "class")
