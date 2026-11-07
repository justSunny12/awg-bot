"""core/dns/local — вопросы своему резолверу (127.0.0.1) и обзор mDNS в
локальной сети шлюза; провод и фасад агента `infra/gwguard` (статистика
апстримов, записи соседей, интерфейс локальной сети по подсети, avahi).

Хост — подставной (`FakeHost`): проверяется, какую команду собрал core, что
вернулось клиенту и каким отказом.

Цена ошибки:
- имя запроса не по форме ушло программе — аргумент `dig` от root собран из
  присланного (`-f файл`, `@чужой.сервер`): запрос ушёл бы наружу, мимо
  своего резолвера, тем самым периодическим рисунком, от которого уходили;
- вид или класс записи вне перечня — то же самое через другое поле;
- «dig не ответил» прочитан как «апстримов нет» — монитор шлюза краснеет
  «резолвер без апстримов» на живом dnsmasq, а записи соседей снимаются;
- вывод обзора без предела — ответ core растёт без края, а обрезанный посреди
  строки — записи SMB соседям с обрубленным адресом;
- интерфейс локальной сети найден не тот (мост docker, линк, `lo`) — фиды и
  обвязка локальной сети встают не туда;
- гостевой экземпляр дошёл до core — граница песочницы резерва снята.
"""
from __future__ import annotations

import json

import pytest

from awgbot.common import config, timeouts
from awgbot.core.dns import api as dns_api
from awgbot.core.dns.local import BROWSE_S, DIG_TIME_S, READ_S
from awgbot.core.dns.model import ANSWER, ANSWERS, MDNS_OUT, QNAME
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, File, core_over

pytestmark = pytest.mark.unit

DIG = ("dig", "+short", f"+time={DIG_TIME_S}", "+tries=1", "@127.0.0.1")
VERSION = ("avahi-browse", "--version")
BROWSE = ("avahi-browse", "-rtpk", "_smb._tcp")
STATS = '"10.9.1.1#53 1234 5"\n"1.1.1.1#53@awg0 7 7"\n'
SMB = ("+;br0;IPv4;NASPi5;Microsoft Windows Network;local\n"
       "=;br0;IPv4;NASPi5;Microsoft Windows Network;local;naspi5.local;192.168.68.10;445;\n")


class Env:
    def __init__(self):
        self.host = FakeHost()
        self.core = core_over(self.host)
        self.stub = self.client()

    def client(self, cls="agent"):
        self.ip = InProc(self.core.dispatcher, client=cls, part=cls, via="core")
        self.ip.hello()
        return remote(dns_api.Api, "dns", self.ip)

    def refusal(self, call, *args):
        with pytest.raises(RemoteError) as ei:
            call(*args)
        return ei.value


@pytest.fixture
def env():
    return Env()


def test_the_kinds_and_time_classes():
    """Обзор mDNS ждёт ответов сети до 15 с — классом «применение»; вопросы
    резолверу короче — «чтение». Срок программы короче класса: отказ должен
    успеть уйти ответом."""
    ops = ops_of(dns_api.Api, "dns")
    assert {n: kind_of(ops[n]) for n in ("query_local", "mdns_ready", "mdns_browse")} == {
        "query_local": "read", "mdns_ready": "read", "mdns_browse": "read"}
    assert time_ms(ops["mdns_browse"]) == timeouts.CLASS_MS["apply"]
    assert time_ms(ops["query_local"]) == timeouts.CLASS_MS["read"]
    assert DIG_TIME_S < READ_S < timeouts.LOCAL_READ and BROWSE_S < timeouts.LOCAL_APPLY


# ── query_local ──────────────────────────────────────────────────────────────

def test_a_query_asks_only_the_own_resolver_once(env):
    env.host.on(DIG, Done(0, STATS, ""))
    assert env.stub.query_local("servers.bind", "TXT", "CH") == ('"10.9.1.1#53 1234 5"', '"1.1.1.1#53@awg0 7 7"')
    assert env.host.commands() == [DIG + ("servers.bind", "CH", "TXT")], env.host.commands()
    assert [e.timeout for e in env.host.events] == [READ_S]


@pytest.mark.parametrize("qtype", ["A", "PTR", "TXT", "SRV"])
def test_every_listed_kind_of_record_is_asked_in_class_in(env, qtype):
    env.host.on(DIG, Done(0, "192.168.68.10\n", ""))
    assert env.stub.query_local("naspi5.awg.internal", qtype, "IN") == ("192.168.68.10",)
    assert env.host.commands()[-1][-3:] == ("naspi5.awg.internal", "IN", qtype)


@pytest.mark.parametrize("out", ["", "\n\n", "   \n"])
def test_no_record_is_an_empty_answer(env, out):
    env.host.on(DIG, Done(0, out, ""))
    assert env.stub.query_local("nothing.local", "A", "IN") == ()


def test_lines_are_stripped_and_cut_to_the_limits(env):
    long = '"' + "x" * (ANSWER + 50) + '"'
    env.host.on(DIG, Done(0, "  a  \n" + long + "\n" + "".join(f"10.0.{i // 256}.{i % 256}\n" for i in range(ANSWERS + 9)),
                          ""))
    got = env.stub.query_local("many.local", "A", "IN")
    assert len(got) == ANSWERS and got[0] == "a" and got[1] == long[:ANSWER], (len(got), got[:2])


@pytest.mark.parametrize("answer, word", [
    (Done(9, ";; connection timed out; no servers could be reached\n", ""), "failed"),
    (ApiError("unavailable", {"cmd": "dig"}), "unavailable"),
    (ApiError("failed", {"cmd": "dig", "why": "timeout"}), "failed"),
])
def test_a_resolver_that_did_not_answer_is_a_refusal_not_an_empty_answer(env, answer, word):
    env.host.on(DIG, answer)
    e = env.refusal(env.stub.query_local, "servers.bind", "TXT", "CH")
    assert e.name == word, e.data
    if isinstance(answer, Done):
        assert e.data.get("code") == 9 and "timed out" in e.data.get("tail", ""), e.data


@pytest.mark.parametrize("name", ["", "-f", "@203.0.113.1", "a b", "a;b", "a\nb", "+tcp", ".x", "x" * 254,
                                  "имя.local"])
def test_a_name_out_of_shape_never_reaches_the_program(env, name):
    """Имя, начатое с `-`, `+` или `@`, программа читает ключом: `@сервер` увёл
    бы запрос мимо своего резолвера наружу."""
    if len(name) > QNAME:
        with pytest.raises(ValueError):
            env.stub.query_local(name, "A", "IN")
    else:
        e = env.refusal(env.stub.query_local, name, "A", "IN")
        assert (e.name, e.data.get("path"), e.data.get("why")) == ("invalid", "name", "shape"), e.data
    assert env.host.commands() == [], f"{name!r} ушло программе"


def test_the_longest_allowed_name_is_asked(env):
    name = "a" * QNAME
    env.stub.query_local(name, "A", "IN")
    assert env.host.commands() == [DIG + (name, "IN", "A")]


@pytest.mark.parametrize("qtype, qclass", [("AAAA", "IN"), ("ANY", "IN"), ("A", "HS"), ("a", "IN"),
                                           ("A", "in"), ("-f", "IN")])
def test_a_kind_or_class_outside_the_list_is_refused_by_the_codec(env, qtype, qclass):
    with pytest.raises(ValueError):
        env.stub.query_local("x.local", qtype, qclass)
    with pytest.raises(RemoteError) as ei:
        env.ip.call("dns.query_local", {"name": "x.local", "qtype": qtype, "qclass": qclass})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == [], env.host.commands()


# ── mdns ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer, want", [
    (Done(0, "avahi-browse 0.8\n", ""), True),
    (Done(1, "", "oops"), False),
    (ApiError("unavailable", {"cmd": "avahi-browse"}), False),
    (ApiError("failed", {"cmd": "avahi-browse", "why": "timeout"}), False),
])
def test_mdns_ready_is_whether_the_browser_runs(env, answer, want):
    env.host.on(VERSION, answer)
    assert env.stub.mdns_ready() is want
    assert env.host.commands() == [VERSION]


def test_browse_gives_the_program_output_as_is(env):
    env.host.on(BROWSE, Done(0, SMB, ""))
    assert env.stub.mdns_browse("_smb._tcp") == SMB
    assert env.host.commands() == [BROWSE] and [e.timeout for e in env.host.events] == [BROWSE_S]


def test_a_long_browse_is_cut_at_a_line_boundary(env):
    line = "=;br0;IPv4;" + "N" * 80 + ";Microsoft Windows Network;local;h.local;192.168.68.10;445;\n"
    out = line * (MDNS_OUT // len(line) + 20)
    env.host.on(BROWSE, Done(0, out, ""))
    got = env.stub.mdns_browse("_smb._tcp")
    assert len(got) <= MDNS_OUT and got.endswith(line.rstrip("\n")), got[-120:]
    assert all(ln + "\n" == line for ln in got.split("\n")), "строка обрезана посреди"


def test_a_browse_exactly_at_the_limit_is_whole(env):
    out = ("x" * 99 + "\n") * (MDNS_OUT // 100)
    assert len(out) <= MDNS_OUT
    env.host.on(BROWSE, Done(0, out, ""))
    assert env.stub.mdns_browse("_smb._tcp") == out


@pytest.mark.parametrize("answer, word", [
    (Done(255, "", "Failed to create client object: Daemon not running"), "failed"),
    (ApiError("unavailable", {"cmd": "avahi-browse"}), "unavailable"),
])
def test_a_browse_that_failed_is_a_refusal(env, answer, word):
    """Обзор не удался — отказ, а не «соседей нет»: пустой обзор снял бы
    записи SMB у соседей, отказ — нет (промахом гистерезиса не считается)."""
    env.host.on(BROWSE, answer)
    assert env.refusal(env.stub.mdns_browse, "_smb._tcp").name == word


@pytest.mark.parametrize("service", ["_http._tcp", "_smb._tcp --all", "-a"])
def test_only_the_listed_service_is_browsed(env, service):
    with pytest.raises(ValueError):
        env.stub.mdns_browse(service)
    with pytest.raises(RemoteError) as ei:
        env.ip.call("dns.mdns_browse", {"service": service})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == []


@pytest.mark.parametrize("cls", ["guest", "cli", "open"])
@pytest.mark.parametrize("method, params", [
    ("dns.query_local", {"name": "servers.bind", "qtype": "TXT", "qclass": "CH"}),
    ("dns.mdns_ready", {}), ("dns.mdns_browse", {"service": "_smb._tcp"})])
def test_other_classes_have_none_of_these_operations(env, cls, method, params):
    env.client(cls)
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "unknown_op", ei.value
    assert env.host.events == []


# ── юнит avahi-daemon читается ───────────────────────────────────────────────

def test_the_avahi_unit_state_is_readable_but_not_editable(env):
    from awgbot.core.unit import api as unit_api
    from awgbot.core.unit.model import UnitEnvLine
    units = remote(unit_api.Api, "unit", env.ip)
    env.host.on(("systemctl", "show", "avahi-daemon.service"),
                Done(0, "ActiveState=active\nUnitFileState=enabled\nResult=success\n", ""))
    st = units.state("avahi-daemon.service")
    assert (st.active, st.file_state) == ("active", "enabled"), st
    env.host.files["/etc/systemd/system/avahi-daemon.service"] = File(b"[Service]\n", 0o644)
    with pytest.raises(RemoteError) as ei:
        units.env_put("avahi-daemon.service", (UnitEnvLine("X", "1"),))
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "readonly"), ei.value.data
    assert [e for e in env.host.events if e.kind == "write"] == []


# ── фасад агента ─────────────────────────────────────────────────────────────

@pytest.fixture
def gw(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", False)
    return core_inproc


def test_upstream_stats_reads_sent_and_failed_per_server(gw):
    from awgbot.infra import gwguard
    gw.host.on(DIG, Done(0, STATS, ""))
    assert gwguard.upstream_stats() == {"10.9.1.1#53": (1234, 5), "1.1.1.1#53@awg0": (7, 7)}
    assert gw.host.commands() == [DIG + ("servers.bind", "CH", "TXT")], "спросили не dnsmasq и не статистику"


def test_upstream_stats_on_an_empty_or_odd_answer_is_an_empty_dict(gw):
    from awgbot.infra import gwguard
    gw.host.on(DIG, Done(0, "", ""))
    assert gwguard.upstream_stats() == {}
    gw.host.on(DIG, Done(0, ";; connection timed out; no servers could be reached\n", ""))
    assert gwguard.upstream_stats() == {}, "текст ошибки dig разобран как статистика"


@pytest.mark.parametrize("answer", [ApiError("unavailable", {"cmd": "dig"}), Done(9, '"10.9.1.1#53 1 0"\n', ""),
                                    ApiError("failed", {"cmd": "dig", "why": "timeout"})])
def test_upstream_stats_is_none_when_dig_cannot_answer(gw, answer):
    """dig нет, завис или вернул ошибку — «нечем проверить», а не пустая
    статистика и не исключение посреди тика монитора."""
    from awgbot.infra import gwguard
    gw.host.on(DIG, answer)
    assert gwguard.upstream_stats() is None


def test_dns_local_asks_in_class_in_and_ptr_by_default(gw):
    from awgbot.infra import gwguard
    gw.host.on(DIG, Done(0, "naspi5.awg.internal.\n", ""))
    assert gwguard.dns_local("10.68.168.192.in-addr.arpa") == ["naspi5.awg.internal."]
    assert gw.host.commands()[-1] == DIG + ("10.68.168.192.in-addr.arpa", "IN", "PTR")
    gw.host.on(DIG, Done(0, "", ""))
    assert gwguard.dns_local("naspi5.awg.internal", "A") == [], "записи нет — пустой список, не None"
    assert gw.host.commands()[-1][-1] == "A"


def test_dns_local_failure_or_bad_arguments_is_none(gw):
    from awgbot.infra import gwguard
    gw.host.on(DIG, Done(9, "", "timed out"))
    assert gwguard.dns_local("naspi5.awg.internal") is None
    n = len(gw.host.commands())
    assert gwguard.dns_local("naspi5.awg.internal", "AAAA") is None, "вид вне перечня — не узнать, не исключение"
    assert gwguard.dns_local("-f /etc/shadow") is None
    assert len(gw.host.commands()) == n, "аргумент не по договору дошёл до программы"


def _addrs(gw, *links):
    gw.host.on(("ip", "-j", "-4", "addr", "show"), Done(0, json.dumps(
        [{"ifname": n, "addr_info": [{"family": "inet", "local": a.split("/")[0], "prefixlen": int(a.split("/")[1])}
                                     for a in addrs]} for n, addrs in links]), ""))


def test_iface_for_subnet_finds_the_lan_interface_and_skips_ours_and_containers(gw):
    """Тем же правилом, что `lan_iface_for` скрипта обвязки: `lo`, интерфейсы
    AWG, veth, мосты docker (`br-…`, `docker…`) — не локальная сеть; мост
    `br0` — да."""
    from awgbot.infra import gwguard
    _addrs(gw, ("lo", ["127.0.0.1/8"]), ("awglink", ["192.168.68.2/24"]), ("veth1a2b", ["192.168.68.3/24"]),
           ("br-0f1e2d", ["192.168.68.4/24"]), ("docker0", ["192.168.68.5/24"]), ("br0", ["192.168.68.222/24"]),
           ("eth1", ["192.168.68.7/24"]))
    assert gwguard.iface_for_subnet("192.168.68.0/24") == ("br0", "192.168.68.222")
    assert gwguard.iface_for_subnet("10.0.0.0/8") is None
    assert gw.calls == ["iface.addrs_all", "iface.addrs_all"], gw.calls


def test_iface_for_subnet_with_bad_input_or_no_answer_is_none(gw):
    from awgbot.infra import gwguard
    assert gwguard.iface_for_subnet("not-a-net") is None and gw.calls == [], "мусор — без вопроса core"
    gw.host.on(("ip", "-j", "-4", "addr", "show"), Done(0, "not json", ""))
    assert gwguard.iface_for_subnet("192.168.68.0/24") is None
    gw.host.on(("ip", "-j", "-4", "addr", "show"), Done(1, "", "boom"))
    assert gwguard.iface_for_subnet("192.168.68.0/24") is None


def test_avahi_browse_available_follows_the_program_at_core(gw):
    from awgbot.infra import gwguard
    gw.host.on(VERSION, ApiError("unavailable", {"cmd": "avahi-browse"}))
    assert gwguard.avahi_browse_available() is False
    gw.host.on(VERSION, Done(0, "avahi-browse 0.8\n", ""))
    assert gwguard.avahi_browse_available() is True


def test_avahi_browse_gives_the_output_or_none(gw):
    from awgbot.infra import gwguard
    gw.host.on(BROWSE, Done(0, SMB, ""))
    assert gwguard.avahi_browse() == SMB
    gw.host.on(BROWSE, ApiError("unavailable", {"cmd": "avahi-browse"}))
    assert gwguard.avahi_browse() is None
    gw.host.on(BROWSE, Done(255, "", "Daemon not running"))
    assert gwguard.avahi_browse() is None


@pytest.mark.parametrize("out, want", [
    ("ActiveState=active\nUnitFileState=enabled\nResult=success\n", True),
    ("ActiveState=inactive\nUnitFileState=disabled\nResult=success\n", False),
    ("ActiveState=failed\nUnitFileState=enabled\nResult=exit-code\n", False),
    ("", None),
])
@pytest.mark.parametrize("fn, unit", [("avahi_active", "avahi-daemon.service"), ("dnsmasq_active", "dnsmasq.service")])
def test_service_state_comes_from_the_unit_at_core(gw, out, want, fn, unit):
    from awgbot.infra import gwguard
    gw.host.on(("systemctl", "show", unit), Done(0, out, ""))
    assert getattr(gwguard, fn)() is want
    assert gw.calls == ["unit.state"], gw.calls


def test_service_state_without_systemctl_is_none(gw):
    from awgbot.infra import gwguard
    gw.host.on(("systemctl", "show"), ApiError("unavailable", {"cmd": "systemctl"}))
    assert gwguard.avahi_active() is None and gwguard.dnsmasq_active() is None
