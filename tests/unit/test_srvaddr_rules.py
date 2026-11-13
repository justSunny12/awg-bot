"""Общие правила «адрес сервера AWG, по которому до него дошли» (awgbot/common/srvaddr.py): какой
адрес годится, когда рукопожатие свежее, подстановка хоста в строку `Endpoint` конфига.

Эти правила считают одинаково три стороны: шлюз (проба подсказанного адреса), второй сервер
пары (подсказка и свой зонд) и сервер (адрес в документе слота).

Цена ошибки: негодный адрес (петля, многоадресный, `0.0.0.0`) в `Endpoint` — линк шлюза
стучится в никуда по слову резерва; подстановка, меняющая порт или ломающая строку, — зонд и
линк не поднимаются вовсе; «свежим» сочтено давнее рукопожатие — адрес, на котором сервера
уже нет, уезжает шлюзам подсказкой и в документ слота.
"""
from __future__ import annotations

import pytest

from awgbot.common import srvaddr

pytestmark = pytest.mark.unit

CONF = ("[Interface]\nAddress = 169.254.88.5/32\nPrivateKey = DUMMY\nJc = 5\n\n"
        "[Peer]\nPublicKey = DUMMY\nAllowedIPs = 169.254.88.1/32\nEndpoint = 198.51.100.4:43125\n")


@pytest.mark.parametrize("ip", ["203.0.113.7", " 203.0.113.7 ", "10.0.0.5", "192.168.1.9"])
def test_a_unicast_ipv4_is_taken_as_written(ip):
    assert srvaddr.unicast(ip) == ip.strip()


@pytest.mark.parametrize("ip", ["", "0.0.0.0", "127.0.0.1", "224.0.0.1", "255.255.255.255", "240.1.2.3",
                                "vpn.example.org", "2001:db8::1", "203.0.113.7:51820", "203.0.113", None, 7,
                                ["203.0.113.7"]])
def test_anything_else_is_not_an_address_to_knock_at(ip):
    assert srvaddr.unicast(ip) == ""


def test_an_endpoint_splits_into_host_and_port_or_nothing():
    assert srvaddr.split("203.0.113.7:51820") == ("203.0.113.7", 51820)
    assert srvaddr.split("vpn.example.org:443") == ("vpn.example.org", 443)
    for bad in ("", None, "203.0.113.7", "203.0.113.7:", "203.0.113.7:0", "203.0.113.7:70000", "203.0.113.7:x"):
        assert srvaddr.split(bad) == ("", 0), bad


def test_the_peer_host_counts_only_with_a_fresh_handshake():
    now = 1_700_000_000.0
    assert srvaddr.fresh_host("203.0.113.7:51820", int(now) - srvaddr.FRESH_S, now) == "203.0.113.7"
    assert srvaddr.fresh_host("203.0.113.7:51820", int(now) - srvaddr.FRESH_S - 1, now) == ""
    assert srvaddr.fresh_host("203.0.113.7:51820", None, now) == "", "рукопожатия не было"
    assert srvaddr.fresh_host("203.0.113.7:51820", int(now) + 30, now) == "", "рукопожатие из будущего — не свежее"
    assert srvaddr.fresh_host("vpn.example.org:51820", int(now), now) == "", "имя — не адрес"
    assert srvaddr.fresh_host("", int(now), now) == ""


def test_the_host_of_a_config_is_read_from_its_endpoint_line():
    assert srvaddr.conf_host(CONF) == "198.51.100.4"
    assert srvaddr.conf_host(CONF.replace("Endpoint = 198.51.100.4:43125\n", "")) == ""
    assert srvaddr.conf_host(CONF.replace(":43125", "")) == "", "строка без порта — не разобрана"
    assert srvaddr.conf_host("") == ""


def test_the_substitution_changes_the_host_only():
    got = srvaddr.with_host(CONF, "203.0.113.7")
    assert got == CONF.replace("198.51.100.4:43125", "203.0.113.7:43125")
    assert srvaddr.with_host(got, "198.51.100.4") == CONF, "обратная подстановка не вернула текст байт в байт"
    named = CONF.replace("198.51.100.4", "vpn.example.org")
    assert srvaddr.with_host(named, "203.0.113.7") == CONF.replace("198.51.100.4", "203.0.113.7")


@pytest.mark.parametrize("ip", ["", "0.0.0.0", "127.0.0.1", "vpn.example.org", "203.0.113.7:1"])
def test_a_bad_address_leaves_the_config_as_it_was(ip):
    assert srvaddr.with_host(CONF, ip) == CONF


def test_a_config_without_a_readable_endpoint_is_left_as_it_was():
    for conf in (CONF.replace("Endpoint = 198.51.100.4:43125\n", ""), CONF.replace(":43125", ""), ""):
        assert srvaddr.with_host(conf, "203.0.113.7") == conf


def test_the_limits_are_the_agreed_ones():
    """Срок пробы — столько же, сколько шлюз ждёт рукопожатия после перезапуска линка; порог свежести —
    тот же, что у перерезолва аплинка: стороны считают одними числами."""
    from awgbot.agent.gw.cfg import _txn
    from awgbot.agent.gw.reserve import uplink
    assert srvaddr.PROBE_S == _txn.PROBE_SECONDS
    assert srvaddr.FRESH_S == uplink.HANDSHAKE_STALE
    assert (srvaddr.RETRY_S, srvaddr.HOUR_MAX, srvaddr.CAP) == (600, 3, "addr1")
