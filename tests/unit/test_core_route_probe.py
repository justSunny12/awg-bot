"""core/route/probe — зонды транзита и факты обвязки хоста; линк в ядре (iface).

Зонд наружу — TCP с меткой фичи или слота: ровно тот путь, которым ходит
трафик пользователей (метка → таблица → линк → шлюз → его NAT). Метка на
сокете и ICMP требуют прав, поэтому зонд и пинг — у core, а гость (резерв в
зоне) делает то же сам в своём процессе. Факты обвязки (`ip`, сборка
резолвера, его юнит, линк, маршруты подсетей пользователей) core отдаёт
фактом; выводы — у самопроверки. Адреса линка и `AllowedIPs` пира в ядре — у
`iface`.

Цена ошибки: метка, поставленная после соединения, — зонд идёт мимо шлюза
по таблице main и отвечает «жив» за мёртвый шлюз; цели по очереди вместо
разом — поток такта живости висит 2 × N × 4 с и съедает следующий такт;
имя цели, разрешённое в IPv6, — зонд уходит мимо туннеля (маркировка — v4);
маршрут по умолчанию, принятый за маршрут подсети, — самопроверка зелёная,
а ответы пользователям уходят не туда; сборка резолвера без `nftset`,
принятая за годную, — режим включили, а наборы пусты; пинг без медианы —
один выброс в 1200 мс красит линк; `AllowedIPs` пары, поставленные в
конфиг, — маршрут по умолчанию хоста уходит в линк пары; гость, дошедший до
core, — зонд меряет путь хоста, а не зоны.
"""
from __future__ import annotations

import socket
import threading
import types

import pytest

from awgbot.common import config, timeouts
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route import probe as core_probe
from awgbot.core.route.model import (FACT_LINE, PING_COUNT_MAX, PROBE_TARGETS, PROBE_TIMEOUT_MAX, Facts, Probe,
                                     ProbeTarget, SubnetRoute)
from awgbot.core.route.probe import Probes
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import ALLOWED_LIVE
from awgbot.infra import coreclient, routing
from awgbot.infra.routing import backend
from awgbot.infra.routing import rfpeer as rfp
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from tests.corekit import DNSMASQ_NFTSET, Awg, FakeHost, HostFacts, RouteKernel, wgkey
from tests.unit._routing_zone import Zone

pytestmark = pytest.mark.unit

NET, NET2 = "10.8.1.0/24", "10.8.2.0/24"
CONNECTED = {"dst": NET, "dev": "awg0", "protocol": "kernel", "scope": "link", "prefsrc": "10.8.1.1", "flags": []}
VIA = {"dst": NET, "gateway": "172.29.172.2", "dev": "amn0", "flags": []}
DNSMASQ_WITHOUT = ("Dnsmasq version 2.89  Copyright (c) 2000-2022 Simon Kelley\n"
                   "Compile time options: IPv6 GNU-getopt DBus no-UBus i18n IDN2 DHCP DHCPv6 no-Lua TFTP "
                   "conntrack ipset no-nftset auth cryptohash DNSSEC loop-detect inotify dumpfile\n")
DNSMASQ_OLD = ("Dnsmasq version 2.80  Copyright (c) 2000-2018 Simon Kelley\n"
               "Compile time options: IPv6 GNU-getopt DBus i18n IDN DHCP DHCPv6 no-Lua TFTP conntrack "
               "ipset auth nettlehash DNSSEC loop-detect inotify dumpfile\n")
PING_OUT = ("PING 10.99.99.2 (10.99.99.2) 56(84) bytes of data.\n"
            "64 bytes from 10.99.99.2: icmp_seq=1 ttl=64 time=41.2 ms\n"
            "64 bytes from 10.99.99.2: icmp_seq=3 ttl=64 time=45.9 ms\n"
            "64 bytes from 10.99.99.2: icmp_seq=2 ttl=64 time=1200.0 ms\n")


# ── сокет: подставной модуль `socket` для зонда ──────────────────────────────
class _Net:
    """Сеть для `tcp_probe`: что разрешается имя и чем кончается соединение.
    `names` — имя → адрес IPv4 (нет — отказ разрешения, как `gaierror`);
    `refuse` — адреса, где соединение не проходит (`OSError`, как у отказа и
    истёкшего срока); `no_mark` — сокет не даёт метку (нет прав). `log` —
    шаги каждого сокета по порядку."""

    AF_INET, SOCK_STREAM, SOL_SOCKET = socket.AF_INET, socket.SOCK_STREAM, socket.SOL_SOCKET

    def __init__(self):
        self.names: dict[str, str] = {"77.88.8.8": "77.88.8.8", "8.8.8.8": "8.8.8.8", "ya.ru": "5.255.255.242"}
        self.refuse: set[str] = set()
        self.no_mark = False
        self.log: list[list] = []
        self.asked: list[tuple] = []

    def getaddrinfo(self, host, port, family=0, kind=0, *a):
        self.asked.append((host, port, family, kind))
        if host not in self.names:
            raise socket.gaierror(-2, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (self.names[host], port))]

    def socket(self, family, kind, proto=0):
        steps: list = [("socket", family, kind)]
        self.log.append(steps)
        net = self

        class _Sock:
            def setsockopt(self, level, opt, value):
                steps.append(("setsockopt", level, opt, value))
                if net.no_mark:
                    raise PermissionError(1, "Operation not permitted")

            def settimeout(self, t):
                steps.append(("settimeout", t))

            def connect(self, addr):
                steps.append(("connect", addr))
                if addr[0] in net.refuse:
                    raise TimeoutError("timed out")

            def close(self):
                steps.append(("close",))
        return _Sock()


@pytest.fixture
def net(monkeypatch):
    n = _Net()
    monkeypatch.setattr(core_probe, "socket", types.SimpleNamespace(
        AF_INET=n.AF_INET, SOCK_STREAM=n.SOCK_STREAM, SOL_SOCKET=n.SOL_SOCKET, getaddrinfo=n.getaddrinfo,
        socket=n.socket))
    return n


def _kinds(steps):
    return [s[0] for s in steps]


# ── tcp_probe ────────────────────────────────────────────────────────────────
def test_the_mark_is_set_before_the_connection_and_the_socket_is_closed(net):
    """Метка после `connect` — SYN уже ушёл по таблице main мимо шлюза, и
    зонд отвечает «жив» за мёртвый шлюз."""
    ms = core_probe.tcp_probe("77.88.8.8", 53, 4.0, 0x10)
    assert isinstance(ms, int) and ms >= 0, ms
    (steps,) = net.log
    assert _kinds(steps) == ["socket", "setsockopt", "settimeout", "connect", "close"], steps
    assert steps[1] == ("setsockopt", socket.SOL_SOCKET, core_probe.SO_MARK, 0x10), steps[1]
    assert steps[2] == ("settimeout", 4.0) and steps[3] == ("connect", ("77.88.8.8", 53)), steps


def test_the_name_is_resolved_to_ipv4_only(net):
    """Туннели и маркировка — IPv4: имя, разрешённое в IPv6, ушло бы мимо линка."""
    assert core_probe.tcp_probe("ya.ru", 443, 2.0, 1) is not None
    assert net.asked == [("ya.ru", 443, socket.AF_INET, socket.SOCK_STREAM)], net.asked
    assert net.log[0][0] == ("socket", socket.AF_INET, socket.SOCK_STREAM)
    assert ("connect", ("5.255.255.242", 443)) in net.log[0]


def test_a_refused_or_timed_out_connection_is_none_and_the_socket_is_closed(net):
    net.refuse.add("8.8.8.8")
    assert core_probe.tcp_probe("8.8.8.8", 53, 1.0, 1) is None
    assert net.log[0][-1] == ("close",), "сокет после отказа не закрыт — дескрипторы копятся каждый такт"


def test_a_name_that_does_not_resolve_is_none_without_a_socket(net):
    assert core_probe.tcp_probe("no-such.invalid", 53, 1.0, 1) is None
    assert net.log == [], "сокет открыт для имени, которое не разрешилось"


def test_a_socket_without_the_right_to_mark_is_none_not_a_crash(net):
    """Без права ставить метку (нет CAP_NET_ADMIN) зонд не проходит, а не
    уходит без метки по таблице main."""
    net.no_mark = True
    assert core_probe.tcp_probe("77.88.8.8", 53, 1.0, 1) is None
    assert "connect" not in _kinds(net.log[0]), "соединение без метки — путь мимо шлюза"
    assert net.log[0][-1] == ("close",)


# ── probe_any ────────────────────────────────────────────────────────────────
def test_probe_any_without_targets_is_a_miss_and_opens_nothing(net):
    assert core_probe.probe_any([], 4.0, 1) == Probe(False, None)
    assert net.log == []


def test_probe_any_with_every_target_failing_is_a_miss(net):
    net.refuse |= {"77.88.8.8", "8.8.8.8"}
    assert core_probe.probe_any([("77.88.8.8", 53), ("8.8.8.8", 53)], 1.0, 1) == Probe(False, None)
    assert len(net.log) == 2, "спрошены не все цели"


def test_probe_any_answers_with_the_first_success_without_waiting_for_the_slow(monkeypatch):
    """Одна попытка — ко всем целям разом: медленная цель не держит ответ,
    цели идут в разных потоках."""
    gate = threading.Event()
    seen = []

    def tcp(host, port, timeout, mark):
        seen.append((host, port, mark, threading.get_ident()))
        if host == "slow":
            gate.wait(5)
            return None
        return 17 if host == "fast" else None
    monkeypatch.setattr(core_probe, "tcp_probe", tcp)
    try:
        got = core_probe.probe_any([("slow", 53), ("dead", 53), ("fast", 443)], 4.0, 0x4)
        assert got == Probe(True, 17), got
        assert not gate.is_set(), "ждали медленную цель, хотя быстрая уже ответила"
        assert {(h, p, m) for h, p, m, _ in seen} == {("slow", 53, 4), ("dead", 53, 4), ("fast", 443, 4)}, seen
        tid = {h: t for h, _p, _m, t in seen}
        assert tid["slow"] != tid["fast"], "быстрая цель ждала медленную в одном потоке — последовательно"
    finally:
        gate.set()


def test_probe_any_with_one_target_answers_its_latency(net):
    got = core_probe.probe_any([("77.88.8.8", 53)], 4.0, 1)
    assert got.ok is True and isinstance(got.ms, int), got


# ── разбор: пинг, маршрут подсети, сборка резолвера ──────────────────────────
@pytest.mark.parametrize("out, want", [
    (PING_OUT, 46),
    ("64 bytes from x: time=10.0 ms\n64 bytes from x: time=20.0 ms\n", 20),
    ("64 bytes from x: time=0.4 ms\n", 0),
    ("PING 10.99.99.2 (10.99.99.2) 56(84) bytes of data.\n\n--- 3 packets transmitted, 0 received\n", None),
    ("", None),
], ids=["median-of-three", "even-count", "sub-ms", "all-lost", "empty"])
def test_ping_output_gives_the_median_and_nothing_for_full_loss(out, want):
    """Медиана, а не среднее: один выброс в 1200 мс не красит исправный линк;
    потерянные ответы не считаются, полный отказ — None, а не ноль."""
    assert core_probe.parse_ping(out) == want


def test_ping_argv_and_budget_fit_the_operation_class():
    """Программе — пауза между запросами и ожидание последнего; на пределах
    договора бюджет меньше класса операции, иначе отказ не успел бы уйти ответом."""
    assert core_probe.ping_argv("10.99.99.2", 3, 2) == ["ping", "-c", "3", "-i", "0.3", "-W", "2", "10.99.99.2"]
    assert core_probe.ping_budget(3, 2) >= 3 * 2, "бюджет короче самих запросов — пинг срезан на полпути"
    assert core_probe.ping_budget(PING_COUNT_MAX, PROBE_TIMEOUT_MAX) < timeouts.CLASS_MS["apply"] / 1000


@pytest.mark.parametrize("routes, want", [
    ([CONNECTED], SubnetRoute(True, "awg0", None, f"{NET} dev awg0")),
    ([VIA], SubnetRoute(True, "amn0", "172.29.172.2", f"{NET} via 172.29.172.2 dev amn0")),
    ([], SubnetRoute(False, None, None, "")),
    ([{"dst": "default", "gateway": "203.0.113.1", "dev": "eth0"}], SubnetRoute(False, None, None, "")),
    ([{"dst": "default", "dev": "eth0"}, CONNECTED], SubnetRoute(True, "awg0", None, f"{NET} dev awg0")),
    (["garbage", None, CONNECTED], SubnetRoute(True, "awg0", None, f"{NET} dev awg0")),
], ids=["connected", "via", "none", "default-only", "default-then-explicit", "junk-items"])
def test_the_subnet_route_is_the_first_explicit_one(routes, want):
    """Маршрут по умолчанию — не маршрут подсети: он найдётся почти всегда, и
    проверка «маршрут есть» стала бы ложноположительной."""
    assert core_probe.subnet_route_of(routes) == want


@pytest.mark.parametrize("bad", [
    {"dst": NET, "dev": "awg0; reboot", "gateway": "172.29.172.2"},
    {"dst": NET, "dev": "a" * 16, "gateway": "not-an-address"},
], ids=["dev-with-command", "names-out-of-shape"])
def test_names_out_of_shape_in_the_route_are_not_passed_on(bad):
    """Имя линка и адрес шлюза не по форме в ответ не идут (провод их не
    пропустил бы, и весь ответ фактов упал бы в `internal`); маршрут при этом
    есть — и он ведёт мимо линка пользователей."""
    got = core_probe.subnet_route_of([bad])
    assert got.present is True and got.dev is None, got
    assert got.via is None or got.via == "172.29.172.2", got


def test_the_route_text_is_cut_to_the_fact_line():
    got = core_probe.subnet_route_of([{"dst": NET + "x" * 300, "dev": "awg0"}])
    assert len(got.text) <= FACT_LINE, len(got.text)


@pytest.mark.parametrize("out, nftset", [
    (DNSMASQ_NFTSET, True), (DNSMASQ_WITHOUT, False), (DNSMASQ_OLD, False),
    ("Dnsmasq version 2.90\n", False), ("", False),
], ids=["nftset", "no-nftset", "too-old", "no-options-line", "empty"])
def test_the_resolver_build_is_told_by_its_compile_options(out, nftset):
    """`no-nftset` содержит `nftset` подстрокой — принять его за годную сборку
    значит включить режим, у которого наборы назначений навсегда пусты."""
    version, has = core_probe.dnsmasq_build(out)
    assert has is nftset, (out, has)
    assert version == (out.strip().splitlines()[0] if out.strip() else ""), version
    assert len(version) <= FACT_LINE


# ── Probes на подставном хосте ───────────────────────────────────────────────
class _Host:
    """Хост для фактов: таблицы и линки — `RouteKernel`, резолвер, юниты и
    пинг — `HostFacts`."""

    def __init__(self):
        self.host = FakeHost()
        self.kernel = RouteKernel(self.host)
        self.facts = HostFacts(self.host)
        self.kernel.subnet_routes[NET] = [CONNECTED]
        self.probes = Probes(self.host, resolver_unit="dnsmasq")

    def asked(self, *prefix):
        return [c for c in self.host.commands() if c[:len(prefix)] == prefix]


@pytest.fixture
def box():
    return _Host()


def test_facts_of_a_healthy_host(box):
    got = box.probes.facts("awglink", (NET,))
    assert got == Facts(True, True, DNSMASQ_NFTSET.splitlines()[0], True, True, True,
                        (SubnetRoute(True, "awg0", None, f"{NET} dev awg0"),)), got
    assert box.host.kinds() == ["run"] * len(box.host.events), "факты изменили файлы хоста"


def test_facts_without_ip_say_so_instead_of_failing(box):
    """Нет `ip` — факт «ip нет», по которому самопроверка говорит человеку
    «ip не установлен на хосте»; отказ всего вопроса вместо факта прятал бы
    эти слова за «core отказал»."""
    box.host.on(("ip",), ApiError("unavailable", {"cmd": "ip"}))
    got = box.probes.facts("awglink", (NET,))
    assert got.ip is False and got.link is False, got
    assert got.subnets == (SubnetRoute(False, None, None, ""),), got.subnets


def test_facts_without_ip_and_without_subnets(box):
    box.host.on(("ip",), ApiError("unavailable", {"cmd": "ip"}))
    got = box.probes.facts(None, ())
    assert (got.ip, got.link, got.subnets) == (False, None, ()), got


def test_facts_ask_the_second_spelling_of_the_ip_version(box):
    """`ip -V` у части сборок iproute2 не понимается — тогда `ip --version`."""
    box.host.on(("ip", "-V"), Done(255, "", 'Option "-V" is unknown'))
    assert box.probes.facts(None, ()).ip is True
    assert box.asked("ip", "--version") == [("ip", "--version")]


@pytest.mark.parametrize("version, present, nftset", [
    (None, False, False), (DNSMASQ_WITHOUT, True, False), (DNSMASQ_OLD, True, False), (DNSMASQ_NFTSET, True, True),
], ids=["no-dnsmasq", "no-nftset", "too-old", "nftset"])
def test_facts_tell_the_resolver_and_its_build(box, version, present, nftset):
    box.facts.dnsmasq = version
    got = box.probes.facts(None, ())
    assert (got.dnsmasq, got.nftset) == (present, nftset), got
    assert got.dnsmasq_version == ("" if version is None else version.splitlines()[0])
    assert box.asked("dnsmasq") == [("dnsmasq", "--version")], "сборку резолвера спрашивают не один раз"


def test_a_resolver_that_hangs_is_a_refusal_not_no_resolver(box):
    """Резолвер не ответил в срок — это не «резолвера нет»: иначе самопроверка
    сказала бы человеку поставить то, что стоит."""
    box.host.on(("dnsmasq", "--version"), ApiError("failed", {"cmd": "dnsmasq", "why": "timeout"}))
    with pytest.raises(ApiError) as ei:
        box.probes.facts(None, ())
    assert ei.value.name == "failed", ei.value


@pytest.mark.parametrize("units, want", [({"dnsmasq.service"}, True), (set(), False), ({"unbound.service"}, False)])
def test_facts_tell_whether_the_resolver_unit_exists(box, units, want):
    """Пакет dnsmasq-base кладёт программу без юнита: перезапускать резолвер
    после правки списков было бы нечем."""
    box.facts.units = units
    assert box.probes.facts(None, ()).resolver_unit is want
    assert box.asked("systemctl") == [("systemctl", "list-unit-files", "dnsmasq.service")], box.asked("systemctl")


def test_facts_use_the_resolver_unit_named_at_build(box):
    box.facts.units = {"dnsmasq-awg.service"}
    got = Probes(box.host, resolver_unit="dnsmasq-awg").facts(None, ())
    assert got.resolver_unit is True


@pytest.mark.parametrize("link, want", [(None, None), ("awglink", True), ("awgnone", False)])
def test_facts_tell_the_link_only_when_asked(box, link, want):
    assert box.probes.facts(link, ()).link is want
    assert box.asked("ip", "link") == ([] if link is None else [("ip", "link", "show", link)])


def test_facts_give_a_route_per_subnet_in_order(box):
    box.kernel.subnet_routes[NET2] = [VIA | {"dst": NET2}]
    got = box.probes.facts(None, (NET2, NET, "10.8.3.0/24"))
    assert [(r.present, r.dev) for r in got.subnets] == [(True, "amn0"), (True, "awg0"), (False, None)], got.subnets
    assert box.asked("ip", "-j", "route") == [("ip", "-j", "route", "show", n) for n in (NET2, NET, "10.8.3.0/24")]


@pytest.mark.parametrize("answer", [Done(2, "", "Error: any valid prefix is expected"), Done(0, "not json", "")],
                         ids=["nonzero", "not-json"])
def test_an_unreadable_route_answer_is_no_route(box, answer):
    box.host.on(("ip", "-j", "route", "show"), answer)
    assert box.probes.facts(None, (NET,)).subnets == (SubnetRoute(False, None, None, ""),)


def test_ping_runs_the_program_with_its_budget(box):
    box.facts.rtt["10.99.99.2"] = [41.2, 45.9, 1200.0]
    assert box.probes.ping("10.99.99.2", 3, 2) == 46
    (ev,) = [e for e in box.host.events if e.argv[:1] == ("ping",)]
    assert ev.argv == ("ping", "-c", "3", "-i", "0.3", "-W", "2", "10.99.99.2")
    assert ev.timeout == core_probe.ping_budget(3, 2), ev.timeout


def test_ping_without_answers_is_none_not_a_refusal(box):
    """Ни одного ответа — `ping` выходит с кодом 1: это «не отвечает», а не отказ программы."""
    assert box.probes.ping("10.99.99.2", 3, 2) is None


# ── провод: клиент → core в том же процессе ──────────────────────────────────
@pytest.fixture
def core(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", False)
    core_inproc.route.subnet_routes[NET] = [CONNECTED]
    return core_inproc


def test_probe_and_ping_are_reads_with_the_time_of_an_apply():
    """Зонд и пинг ничего не меняют, но идут секундами: класс времени —
    применения (60 с), иначе срок чтения (5 с) обрывал бы зонд на пределе
    договора. Факты — тоже: до десятка программ по сроку чтения каждая, в класс
    «чтение» не укладываются."""
    ops = ops_of(route_api.Api, "route")
    assert [kind_of(ops[n]) for n in ("probe", "ping", "facts")] == ["read"] * 3
    assert time_ms(ops["probe"]) == time_ms(ops["ping"]) == timeouts.CLASS_MS["apply"]
    assert time_ms(ops["facts"]) == timeouts.CLASS_MS["apply"]
    assert PROBE_TIMEOUT_MAX * 1000 < timeouts.CLASS_MS["apply"]


def test_probe_over_the_wire_tries_every_target_with_the_mark(core, monkeypatch):
    seen = []
    monkeypatch.setattr(core_probe, "tcp_probe", lambda h, p, t, m: seen.append((h, p, t, m)) or (12 if h == "8.8.8.8" else None))
    got = coreclient.route().probe((ProbeTarget("77.88.8.8", 53), ProbeTarget("8.8.8.8", 53)), 4, 0x2)
    assert got == Probe(True, 12), got
    assert sorted(seen) == [("77.88.8.8", 53, 4.0, 2), ("8.8.8.8", 53, 4.0, 2)], seen
    assert core.calls == ["route.probe"]


@pytest.mark.parametrize("params, path", [
    ({"targets": [{"host": f"h{i}", "port": 53} for i in range(PROBE_TARGETS + 1)], "timeout": 4, "mark": 1}, "$.targets"),
    ({"targets": [{"host": "x" * 254, "port": 53}], "timeout": 4, "mark": 1}, "$.targets"),
    ({"targets": [{"host": "8.8.8.8", "port": 0}], "timeout": 4, "mark": 1}, "$.targets"),
    ({"targets": [{"host": "8.8.8.8", "port": 53}], "timeout": PROBE_TIMEOUT_MAX + 1, "mark": 1}, "$.timeout"),
    ({"targets": [{"host": "8.8.8.8", "port": 53}], "timeout": 0, "mark": 1}, "$.timeout"),
    ({"targets": [{"host": "8.8.8.8", "port": 53}], "timeout": 4, "mark": 0}, "$.mark"),
], ids=["too-many-targets", "long-name", "port-zero", "timeout-above", "timeout-zero", "mark-zero"])
def test_probe_out_of_the_contract_is_invalid_before_any_socket(core, monkeypatch, params, path):
    """Срок сверх десяти секунд — зонд, который держит такт; метка 0 — зонд
    по таблице main, мимо шлюза. Отказ кодека до модуля: ни одного сокета."""
    monkeypatch.setattr(core_probe, "tcp_probe", lambda *a: pytest.fail("зонд вне договора дошёл до сокета"))
    with pytest.raises(RemoteError) as ei:
        core.call("route.probe", params)
    assert ei.value.name == "invalid" and str(ei.value.data.get("path")).startswith(path), ei.value.data


def test_ping_over_the_wire_answers_the_median(core):
    core.facts.rtt["10.99.99.2"] = [41.2, 45.9, 1200.0]
    assert coreclient.route().ping("10.99.99.2", 3, 2) == 46
    assert coreclient.route().ping("10.99.99.6", 3, 2) is None, "без ответов — не None"
    pings = [c for c in core.host.commands() if c[0] == "ping"]
    assert pings == [("ping", "-c", "3", "-i", "0.3", "-W", "2", "10.99.99.2"),
                     ("ping", "-c", "3", "-i", "0.3", "-W", "2", "10.99.99.6")], pings


@pytest.mark.parametrize("params, path", [
    ({"addr": "10.99.99.2", "count": PING_COUNT_MAX + 1, "timeout": 2}, "$.count"),
    ({"addr": "10.99.99.2", "count": 0, "timeout": 2}, "$.count"),
    ({"addr": "10.99.99.2", "count": 3, "timeout": PROBE_TIMEOUT_MAX + 1}, "$.timeout"),
    ({"addr": "-f", "count": 3, "timeout": 2}, "$.addr"),
    ({"addr": "ya.ru", "count": 3, "timeout": 2}, "$.addr"),
], ids=["count-above", "count-zero", "timeout-above", "flag-as-address", "name-as-address"])
def test_ping_out_of_the_contract_never_reaches_the_program(core, params, path):
    """Адрес уходит аргументом `ping`: `-f` вместо адреса — флуд с правами core."""
    with pytest.raises(RemoteError) as ei:
        core.call("route.ping", params)
    assert ei.value.name == "invalid" and str(ei.value.data.get("path")).startswith(path), ei.value.data
    assert [c for c in core.host.commands() if c[0] == "ping"] == []


def test_facts_over_the_wire_come_back_typed(core):
    got = coreclient.route().facts("awglink", (NET,))
    assert type(got) is Facts and type(got.subnets) is tuple and type(got.subnets[0]) is SubnetRoute, got
    assert (got.ip, got.dnsmasq, got.nftset, got.resolver_unit, got.link) == (True, True, True, True, True), got
    assert got.subnets[0].dev == "awg0"
    assert coreclient.route().facts(None, ()).link is None


def test_facts_with_too_many_subnets_are_invalid_before_the_host(core):
    from awgbot.core.route.model import SUBNETS
    with pytest.raises(RemoteError) as ei:
        core.call("route.facts", {"link": None, "subnets": [f"10.{i // 256}.{i % 256}.0/24" for i in range(SUBNETS + 1)]})
    assert ei.value.name == "invalid", ei.value
    assert core.host.commands() == []


# ── iface: адреса линка и AllowedIPs пира в ядре ─────────────────────────────
PAIR = "awgpair"
PEER = wgkey("DUMMYPEER")
PAIR_CONF = ("[Interface]\nPrivateKey = DUMMY-PRIV=\nAddress = 10.99.98.2/30\nListenPort = 47101\n\n"
             f"[Peer]\nPublicKey = {PEER}\nAllowedIPs = 10.99.98.1/32\n")


def test_live_addrs_are_the_kernel_addresses_with_prefix(core):
    core.route.addrs["awglink"] = ["10.99.99.1/30", "169.254.88.1/26"]
    assert coreclient.iface().live_addrs("awglink") == ("10.99.99.1/30", "169.254.88.1/26")


def test_live_addrs_of_a_missing_interface_are_empty(core):
    assert coreclient.iface().live_addrs("awgnone") == ()


def test_live_addrs_skip_what_is_not_ipv4(core):
    core.host.on(("ip", "-j", "-4", "addr"), Done(0, '[{"ifname": "awglink", "addr_info": ['
                 '{"family": "inet6", "local": "fd00::1", "prefixlen": 64},'
                 '{"family": "inet", "local": "10.99.99.1", "prefixlen": 30},'
                 '{"family": "inet", "local": "garbage", "prefixlen": 30}]}]', ""))
    assert coreclient.iface().live_addrs("awglink") == ("10.99.99.1/30",)


def test_live_addrs_with_unreadable_output_are_a_refusal(core):
    """Вывод не JSON — отказ, а не «адресов нет»: иначе зонд решил бы, что
    линка нет, и назвал бы шлюз мёртвым."""
    core.host.on(("ip", "-j", "-4", "addr"), Done(0, "7: awglink inet 10.99.99.1/30", ""))
    with pytest.raises(RemoteError) as ei:
        coreclient.iface().live_addrs("awglink")
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "output"), ei.value


@pytest.fixture
def pair(core):
    aw = core.awg().put(PAIR, PAIR_CONF)
    return aw


def test_peer_allowed_live_widens_in_the_kernel_and_leaves_the_config(pair, core):
    """Широкие `AllowedIPs` в конфиге без `Table = off` — маршрут по умолчанию
    хоста уходит в линк пары; ставятся они только в ядро."""
    before = pair.text(PAIR)
    n = len([e for e in core.host.events if e.kind == "write"])
    coreclient.iface().peer_allowed_live(PAIR, PEER, ("10.99.98.1/32", "0.0.0.0/0"))
    assert pair.kernel[PAIR][PEER] == ["10.99.98.1/32", "0.0.0.0/0"], pair.kernel[PAIR]
    assert pair.text(PAIR) == before and len([e for e in core.host.events if e.kind == "write"]) == n, \
        "широкие AllowedIPs записаны в конфиг"
    assert ("awg", "set", PAIR, "peer", PEER, "allowed-ips", "10.99.98.1/32,0.0.0.0/0") in core.host.commands()


def test_peer_allowed_live_with_nothing_clears_the_peer(pair, core):
    coreclient.iface().peer_allowed_live(PAIR, PEER, ())
    assert pair.kernel[PAIR][PEER] == [], pair.kernel[PAIR]
    assert core.host.commands()[-1] == ("awg", "set", PAIR, "peer", PEER, "allowed-ips", "")


def test_peer_allowed_live_beyond_the_limit_is_invalid_before_the_kernel(pair, core):
    nets = [f"10.{i}.0.0/16" for i in range(ALLOWED_LIVE + 1)]
    with pytest.raises(RemoteError) as ei:
        core.call("iface.peer_allowed_live", {"iface": PAIR, "pub": PEER, "allowed": nets})
    assert ei.value.name == "invalid" and str(ei.value.data.get("path")).startswith("$.allowed"), ei.value.data
    assert [c for c in core.host.commands() if c[:2] == ("awg", "set")] == []


@pytest.mark.parametrize("field, value", [("pub", "garbage"), ("allowed", ["0.0.0.0/0; reboot"]), ("iface", "--help")])
def test_peer_allowed_live_out_of_shape_is_invalid(pair, core, field, value):
    params = {"iface": PAIR, "pub": PEER, "allowed": ["0.0.0.0/0"]} | {field: value}
    with pytest.raises(RemoteError) as ei:
        core.call("iface.peer_allowed_live", params)
    assert ei.value.name == "invalid", ei.value
    assert [c for c in core.host.commands() if c[:2] == ("awg", "set")] == []


def test_peer_allowed_live_on_an_interface_without_a_config_is_invalid(core):
    """`awg set` на имя, которого у core нет, — правка чужого интерфейса хоста."""
    with pytest.raises(RemoteError) as ei:
        coreclient.iface().peer_allowed_live("awgnone", PEER, ("0.0.0.0/0",))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "iface", "why": "unknown"}), ei.value
    assert core.host.commands() == []


def test_peer_allowed_live_refused_by_the_kernel_is_failed_without_keys(pair, core):
    del pair.kernel[PAIR]                                  # интерфейс снят, конфиг остался
    with pytest.raises(RemoteError) as ei:
        coreclient.iface().peer_allowed_live(PAIR, PEER, ("0.0.0.0/0",))
    assert (ei.value.name, ei.value.data.get("cmd"), ei.value.data.get("code")) == ("failed", "awg", 1), ei.value
    core.host.on(("awg", "set"), Done(1, "", "Line unrecognized: `DUMMYPRIVATEKEYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='"))
    with pytest.raises(RemoteError) as ei:
        coreclient.iface().peer_allowed_live(PAIR, PEER, ("0.0.0.0/0",))
    assert "DUMMYPRIVATEKEY" not in repr(ei.value.data), f"ключ в отказе: {ei.value.data!r}"


def test_iface_reads_and_acts_of_the_link():
    ops = ops_of(iface_api.Api, "iface")
    assert (kind_of(ops["live_addrs"]), kind_of(ops["peer_allowed_live"])) == ("read", "act")


# ── фасад на хосте: факты и зонды — у core ───────────────────────────────────
def test_the_facade_probe_hands_every_target_to_core_in_one_call(core, monkeypatch):
    """Одна попытка — один вопрос core со всеми целями: цели идут разом там,
    где ставится метка, а не по очереди вопросами из бота."""
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    seen = []
    monkeypatch.setattr(core_probe, "tcp_probe", lambda h, p, t, m: seen.append(h) or (9 if h == "8.8.8.8" else None))
    assert routing.probe_gateway(["77.88.8.8", "8.8.8.8"], 53, attempts=1, mark=0x4) == routing.PROBE_OK
    assert core.calls == ["route.probe"], core.calls
    assert sorted(seen) == ["77.88.8.8", "8.8.8.8"]
    assert routing.last_probe_latency_ms(0x4) == 9


def test_a_core_refusing_the_probe_is_a_miss_with_a_log_line(core, monkeypatch, caplog):
    """Отказ слоя — вердикт «не прошло» и строка в журнале, а не исключение,
    которое уронило бы такт живости."""
    import logging
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(core, "call", lambda *a, **k: (_ for _ in ()).throw(
        RemoteError("unavailable", {"why": "socket"}, via="core")))
    with caplog.at_level(logging.WARNING, logger="awgbot.routing"):
        assert routing.probes._tcp_probe(["8.8.8.8"], 53, 4.0, 1) is False
    assert any("зонд наружу" in r.getMessage() for r in caplog.records), caplog.text


def test_a_probe_list_longer_than_the_contract_still_probes(core, monkeypatch):
    """Цели зонда — из настройки `routing.probe_targets`: девять целей в ней
    — не повод объявить каждый шлюз мёртвым. Предел провода — забота фасада,
    а не вердикт «шлюз не отвечает» на все слоты разом."""
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(core_probe, "tcp_probe", lambda h, p, t, m: 5)
    targets = [f"198.51.100.{i}" for i in range(1, PROBE_TARGETS + 2)]
    assert routing.probe_gateway(targets, 53, attempts=1) == routing.PROBE_OK


def test_the_facade_ping_goes_to_core_and_takes_the_median(core, monkeypatch):
    core.route.addrs["awglink2"] = ["10.99.99.5/30"]
    core.facts.rtt["10.99.99.6"] = [41.2, 45.9, 1200.0]
    assert routing.ping_peer("awglink2") == 46
    assert [c for c in core.host.commands() if c[0] == "ping"][-1][-1] == "10.99.99.6", "пинг ушёл не на шлюз линка"
    core.facts.rtt.clear()
    assert routing.ping_peer("awglink2") is None
    assert routing.ping_peer("awgnone") is None, "линка нет — пинговать некого"


def test_the_facade_peer_address_and_source_come_from_the_kernel(core):
    core.route.addrs["awglink"] = ["10.99.99.1/30"]
    assert routing.probes.link_peer_address("awglink") == "10.99.99.2"
    assert routing.probes.probe_source("awglink") == "10.99.99.1"
    assert routing.probes.link_peer_address("awgnone") is None and routing.probes.probe_source("awgnone") is None


def test_the_facade_link_state_comes_from_the_peers_at_core(core, monkeypatch):
    aw = core.awg().put("awglink", "[Interface]\nPrivateKey = DUMMY-PRIV=\nAddress = 10.99.99.1/30\n\n"
                                   f"[Peer]\nPublicKey = {PEER}\nAllowedIPs = 0.0.0.0/0\n")
    import time as _time
    now = int(_time.time())
    aw.live[PEER] = ("203.0.113.10:51820", now - 42, 1000, 2000)
    st = routing.probes.link_peer_state("awglink")
    assert st is not None and 40 <= st["age"] <= 45 and (st["rx"], st["tx"]) == (1000, 2000), st
    assert routing.probes.link_peer_endpoint("awglink") == "203.0.113.10"
    assert routing.probes.link_peer_state("awgnone") is None


# ── гость: всё в зоне, core не зовётся ───────────────────────────────────────
@pytest.fixture
def zone(monkeypatch, core_inproc, tmp_path):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    for name in ("route", "iface"):
        monkeypatch.setattr(coreclient, name, lambda: pytest.fail("гость взял клиента core"))
    z = Zone(monkeypatch)
    z.awg = Awg(z.host, awg_dir=str(tmp_path))
    yield z
    assert core_inproc.calls == [], f"гость дошёл до core: {core_inproc.calls}"


def test_guest_probe_runs_in_its_own_process(zone, monkeypatch):
    seen = []
    monkeypatch.setattr(core_probe, "tcp_probe", lambda h, p, t, m: seen.append((h, p, m)) or (7 if h == "8.8.8.8" else None))
    assert routing.probe_gateway(["77.88.8.8", "8.8.8.8"], 53, attempts=1, mark=0x8) == routing.PROBE_OK
    assert sorted(seen) == [("77.88.8.8", 53, 8), ("8.8.8.8", 53, 8)], seen


def test_guest_ping_runs_ping_in_the_zone(zone):
    zone.host.on(("ip", "-4", "-o", "addr", "show", "dev", "awglink"),
                 Done(0, "7: awglink    inet 10.99.99.1/30 scope global awglink\\       valid_lft forever\n", ""))
    zone.facts.rtt["10.99.99.2"] = [41.2, 45.9, 1200.0]
    assert routing.ping_peer("awglink") == 46
    pings = [args for args, _ in zone.runs if args[0] == "ping"]
    assert pings == [("ping", "-c", "3", "-i", "0.3", "-W", "2", "10.99.99.2")], pings


def test_guest_link_state_reads_the_zone_kernel(zone):
    import time as _time
    zone.awg.put("awglink", "[Interface]\nAddress = 10.99.99.1/30\n\n"
                            f"[Peer]\nPublicKey = {PEER}\nAllowedIPs = 0.0.0.0/0\n")
    zone.awg.live[PEER] = ("203.0.113.10:51820", int(_time.time()) - 20, 5, 6)
    st = routing.probes.link_peer_state("awglink")
    assert st is not None and (st["rx"], st["tx"]) == (5, 6), st
    assert ("awg", "show", "awglink", "dump") in [args for args, _ in zone.runs]


def test_guest_widens_the_pair_peer_in_the_zone(zone, tmp_path):
    (tmp_path / f"{PAIR}.conf").write_text(PAIR_CONF, encoding="utf-8")
    zone.awg.put(PAIR, PAIR_CONF)
    assert rfp.allowed_ips_wide(True) is True
    assert zone.awg.kernel[PAIR][PEER] == ["10.99.98.1/32", "0.0.0.0/0"], zone.awg.kernel[PAIR]
    assert rfp.allowed_ips_wide(True) is False, "без изменений — снова awg set"
    assert rfp.allowed_ips_wide(False) is True and zone.awg.kernel[PAIR][PEER] == ["10.99.98.1/32"]


def test_guest_facts_come_from_the_zone(zone):
    zone.kernel.subnet_routes[NET] = [CONNECTED]
    got = backend.get().facts("awglink", [NET])
    assert (got.ip, got.dnsmasq, got.nftset, got.resolver_unit, got.link) == (True, True, True, True, True), got
    assert got.subnets == (SubnetRoute(True, "awg0", None, f"{NET} dev awg0"),)
    zone.missing.add("dnsmasq")
    assert backend.get().facts(None, []).dnsmasq is False


def test_guest_without_ping_is_no_answer(zone):
    zone.host.on(("ip", "-4", "-o", "addr", "show", "dev", "awglink"),
                 Done(0, "7: awglink    inet 10.99.99.1/30 scope global awglink\n", ""))
    zone.missing.add("ping")
    assert routing.ping_peer("awglink") is None
