"""Вопросы своему резолверу (`query_local`, `upstreams`) и обзор mDNS локальной сети шлюза
(`mdns_ready`, `mdns_browse`), а также чистые функции форм записей сервисов (`shaped`,
`reverse_zone`, `zones_of`).

Цена ошибки: запрос, ушедший не к своему резолверу (`@чужой.сервер`), — периодический рисунок
наружу, от которого уходили; «программа не ответила», прочитанное как «апстримов нет», —
монитор шлюза краснеет «резолвер без апстримов» на живом dnsmasq; запись обзора с адресом
IPv6 или повтором — записи SMB соседям с адресом, которого туннель не знает; ответ обзора без
предела — ответ службы хоста растёт без края.
"""
from __future__ import annotations

import pytest

from awgbot.core.dns import model as M
from awgbot.core.dns.model import MDNS_FOUND, MdnsFound, Upstream

from tests5.core.dns._make import AVAHI, DIG, SMB_TYPE
from tests5.kit.core import outcome

STATS = '"10.9.1.1#53 1234 5"\n"192.0.2.53#53 7 7"\n'
SMB = (f"+;br0;IPv4;NASPi5;{SMB_TYPE};local\n"
       f"=;br0;IPv4;NASPi5;{SMB_TYPE};local;naspi5.local;192.168.68.10;445;\n"
       f"=;br0;IPv6;NASPi5;{SMB_TYPE};local;naspi5.local;fe80::1;445;\n"
       f"=;br0;IPv4;NASPi5;{SMB_TYPE};local;naspi5.local;192.168.68.10;445;\n"
       f"=;br0;IPv4;Backup;{SMB_TYPE};local;backup.local;192.168.68.20;445;\n")


# ── query_local ──────────────────────────────────────────────────────────────
def test_the_answer_lines_come_as_printed_and_the_question_goes_to_the_own_resolver(core_gateway, core_system, core_as):
    core_system.program(DIG, out="192.168.68.10\n")
    assert core_as("agent").call("dns.query_local", name="naspi5.awg.internal", qtype="A", qclass="IN") == \
        ("192.168.68.10",)
    [call] = core_system.calls(DIG)
    assert "@127.0.0.1" in call.args, call.args
    assert not [a for a in call.args if a.startswith("@") and a != "@127.0.0.1"], call.args
    assert "naspi5.awg.internal" in call.args


def test_no_record_is_an_empty_answer(core_gateway, core_system, core_as):
    core_system.program(DIG, out="")
    assert core_as("agent").call("dns.query_local", name="none.awg.internal", qtype="A", qclass="IN") == ()


@pytest.mark.parametrize("bad", ["-f/etc/shadow", "@198.51.100.1", "a b", "x;y", "+tcp"])
def test_a_name_out_of_shape_never_reaches_the_program(core_gateway, core_system, core_as, bad):
    core_system.install(DIG)
    err = core_as("agent").refused("dns.query_local", name=bad, qtype="A", qclass="IN")
    assert err.name == "invalid", err
    assert core_system.calls(DIG) == []


def test_without_the_program_the_question_is_unavailable(core_gateway, core_system, core_as):
    err = core_as("agent").refused("dns.query_local", name="naspi5.awg.internal", qtype="A", qclass="IN")
    outcome.assert_refusal(err, "unavailable", "program", program=DIG)


def test_a_resolver_that_does_not_answer_is_failed_not_empty(core_gateway, core_system, core_as):
    core_system.program(DIG, code=9, out=";; connection timed out; no servers could be reached\n")
    err = core_as("agent").refused("dns.query_local", name="naspi5.awg.internal", qtype="A", qclass="IN")
    assert err.name == "failed", err


# ── upstreams ────────────────────────────────────────────────────────────────
def test_upstreams_are_the_counters_of_the_resolver_s_own_record(core_gateway, core_system, core_as):
    core_system.program(DIG, out=STATS)
    got = core_as("agent").call("dns.upstreams")
    assert got == (Upstream("10.9.1.1", 53, 1234, 5), Upstream("192.0.2.53", 53, 7, 7)), got
    [call] = core_system.calls(DIG)
    assert "servers.bind" in call.args and "CH" in call.args and "@127.0.0.1" in call.args, call.args


@pytest.mark.parametrize("answer", [dict(code=9, out=";; connection timed out\n"), dict(out='"garbage"\n')],
                         ids=["silent", "not-in-form"])
def test_upstreams_that_cannot_be_read_are_failed_not_none(core_gateway, core_system, core_as, answer):
    core_system.program(DIG, **answer)
    assert core_as("agent").refused("dns.upstreams").name == "failed"


def test_upstreams_without_the_program_are_unavailable(core_gateway, core_system, core_as):
    outcome.assert_refusal(core_as("agent").refused("dns.upstreams"), "unavailable", "program", program=DIG)


# ── mDNS ─────────────────────────────────────────────────────────────────────
def test_mdns_is_ready_only_with_its_program(core_gateway, core_system, core_as):
    assert core_as("agent").call("dns.mdns_ready") is False
    core_system.program(AVAHI, out="avahi-browse 0.8\n")
    assert core_as("agent").call("dns.mdns_ready") is True


def test_browse_gives_ipv4_records_without_repeats(core_gateway, core_system, core_as):
    core_system.program(AVAHI, out=SMB)
    got = core_as("agent").call("dns.mdns_browse", service="_smb._tcp")
    assert sorted(got, key=lambda f: f.addr) == [MdnsFound("NASPi5", "naspi5.local", "192.168.68.10", 445),
                                                 MdnsFound("Backup", "backup.local", "192.168.68.20", 445)], got


def test_browse_answers_at_most_its_limit_in_the_program_s_order(core_gateway, core_system, core_as):
    lines = "".join(f"=;br0;IPv4;S{i};{SMB_TYPE};local;s{i}.local;10.0.{i // 256}.{i % 256};445;\n"
                    for i in range(MDNS_FOUND + 10))
    core_system.program(AVAHI, out=lines)
    got = core_as("agent").call("dns.mdns_browse", service="_smb._tcp")
    assert len(got) == MDNS_FOUND and got[0].name == "S0" and got[-1].name == f"S{MDNS_FOUND - 1}"


def test_browse_without_the_program_is_unavailable_and_a_failed_one_is_failed(core_gateway, core_system, core_as):
    outcome.assert_refusal(core_as("agent").refused("dns.mdns_browse", service="_smb._tcp"), "unavailable",
                           "program", program=AVAHI)
    core_system.program(AVAHI, code=255, err="Failed to create client object: Daemon not running\n")
    assert core_as("agent").refused("dns.mdns_browse", service="_smb._tcp").name == "failed"


# ── формы записей (чистые функции договора) ──────────────────────────────────
@pytest.mark.parametrize("args, ok", [
    (("NASPi5", "naspi5", "10.240.1.10", 445), True), (("My NAS-1_x", "my-nas", "10.0.0.1", 1), True),
    ((" NAS", "nas", "10.0.0.1", 445), False), (("NAS ", "nas", "10.0.0.1", 445), False),
    (("NAS  x", "nas", "10.0.0.1", 445), False), (("NAS;x", "nas", "10.0.0.1", 445), False),
    (("a" * 64, "nas", "10.0.0.1", 445), False), (("", "nas", "10.0.0.1", 445), False),
    (("NAS", "Nas", "10.0.0.1", 445), False), (("NAS", "-nas", "10.0.0.1", 445), False),
    (("NAS", "nas", "2001:db8::1", 445), False), (("NAS", "nas", "10.0.0.1", 0), False),
    (("NAS", "nas", "10.0.0.1", 65536), False),
])
def test_shaped_says_whether_a_record_is_in_form(args, ok):
    assert M.shaped(*args) is ok, args


def test_reverse_zones_of_subnets():
    assert M.reverse_zone("192.168.68.0/24") == "0.68.168.192.in-addr.arpa"
    assert M.zones_of(["10.8.1.0/24", "192.168.68.0/24", "10.8.1.0/24"]) == ["0.1.8.10.in-addr.arpa",
                                                                             "0.68.168.192.in-addr.arpa"]
    assert M.zones_of([]) == []
