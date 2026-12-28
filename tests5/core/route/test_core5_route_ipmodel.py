"""Подставная политика маршрутизации тестов `route` (`_ip.py`): программа `ip` на диске
подставного корня с моделью правил и маршрутов.

Цена ошибки: модель, которая принимает маршрут в отсутствующий интерфейс, делает зелёным
тело, теряющее «линка нет»; модель, печатающая не ту форму JSON, — тесты разбора, которого на
хосте не будет; таблица без маршрутов, отвеченная пустым списком вместо отказа, — тело,
путающее «таблицы нет» с «не прочитать», не видно.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from tests5.core.route._ip import Ip

ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"}


def _ip(system, *args):
    return subprocess.run([str(system.path("/usr/sbin/ip")), *args], stdin=subprocess.DEVNULL, env=ENV,
                          capture_output=True, timeout=30)


@pytest.fixture()
def ip(core_system):
    return Ip(core_system, links=("awggw1", "eth0"))


def test_rules_and_routes_round_trip_as_json(core_system, ip):
    assert _ip(core_system, "rule", "add", "fwmark", "0x1", "lookup", "100").returncode == 0
    assert _ip(core_system, "route", "replace", "default", "dev", "awggw1", "table", "100").returncode == 0
    rules = json.loads(_ip(core_system, "-j", "rule", "show").stdout)
    assert rules[0]["fwmark"] == "0x1" and rules[0]["table"] == "100" and "priority" in rules[0]
    routes = json.loads(_ip(core_system, "-j", "route", "show", "table", "100").stdout)
    assert routes == [{"dst": "default", "dev": "awggw1", "flags": []}]
    assert ip.default_dev(100) == "awggw1" and ip.fwmark_tables() == [("0x1", "100")]


def test_what_the_kernel_would_refuse_is_refused(core_system, ip):
    assert _ip(core_system, "route", "replace", "default", "dev", "awggw9", "table", "100").returncode == 1
    assert _ip(core_system, "-j", "route", "show", "table", "101").returncode == 2
    assert _ip(core_system, "rule", "del", "fwmark", "0x9", "lookup", "109").returncode == 2
    assert _ip(core_system, "link", "show", "awggw9").returncode == 1


def test_filters_of_route_show_and_ipv6(core_system, ip):
    ip.route("192.168.68.0/24", "eth0", scope="link")
    ip.route("10.1.0.0/16", "eth0", via="192.168.68.1")
    ip.route("2001:db8:68::/64", "eth0", six=True)
    got = json.loads(_ip(core_system, "-j", "route", "show", "dev", "eth0", "scope", "link").stdout)
    assert [r["dst"] for r in got] == ["192.168.68.0/24"]
    got6 = json.loads(_ip(core_system, "-j", "-6", "route", "show", "dev", "eth0").stdout)
    assert [r["dst"] for r in got6] == ["2001:db8:68::/64"]
    ip.fail("route show")
    assert _ip(core_system, "-j", "route", "show", "default").returncode == 2


def test_routes_of_all_tables_name_the_table_except_the_main_one(core_system, ip):
    ip.route("default", "eth0", via="192.168.68.1")
    ip.route("10.1.0.0/16", "eth0", table="100")
    ip.route("default", "awggw1", table="100")
    ip.route("default", "eth0", six=True)
    got = json.loads(_ip(core_system, "-j", "-4", "route", "show", "table", "all", "default").stdout)
    assert got == [{"dst": "default", "dev": "eth0", "flags": [], "gateway": "192.168.68.1"},
                   {"dst": "default", "dev": "awggw1", "flags": [], "table": "100"}]
