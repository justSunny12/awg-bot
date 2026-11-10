"""core/route/gw — маршрут по умолчанию и политика «метка → аплинк» шлюза:
чтение со слов ядра, доставка недостающего, провод и фасад агента
`infra/gwguard` (`default_route*`, `uplink_policy`, `uplink_policy_ensure`).

Хост — подставной (`FakeHost`; политику держит `RouteKernel` из
`tests/corekit.py`: `ip rule` и `ip route` в памяти, как их печатает iproute2).

Цена ошибки:
- адрес роутера взят не так, как его берёт скрипт обвязки (VIA4: первый шлюз,
  в том числе у первого следующего узла, только IPv4), — сверка с правилом
  маскарада роутера расходится всегда, и тик перезапускает обвязку зря;
- правило по метке поставлено с маской — проверка генератора
  (`ip rule list | grep`) его не узнаёт и ставит своё рядом, правил копится по
  одному на перезапуск юнита; правило генератора без маски снято как
  «чужое» — Telegram агента уходит мимо аплинка, и шлюз без связи с ботом;
- отказ `ip` при доставке поднят исключением — тик агента падает целиком, а
  не повторяет на следующем;
- политика прочитана «есть», когда её нет, — бот шлюза молчит до ручного
  перезапуска обвязки.
"""
from __future__ import annotations

import json

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route.gw import OUT_MAX, PUT_S, READ_S, fwmark_of
from awgbot.core.route.model import DefaultRoute, GwPolicy
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, RouteKernel, core_over

pytestmark = pytest.mark.unit

DEFAULT = ("ip", "-j", "route", "show", "default")
RULES = ("ip", "-j", "rule", "show")
TABLE, MARK = 100, 1
GEN_RULE = {"priority": 100, "src": "all", "fwmark": "0x1", "table": "100"}   # так правило генератора печатает ip -j rule

# маршруты по умолчанию из прежних проверок скрипта обвязки: как VIA4 берёт роутер
VIA_CASES = [
    ([{"dst": "default", "gateway": "192.168.1.1", "dev": "eth0"}], "192.168.1.1"),
    ([{"dst": "default", "gateway": "10.0.0.254", "dev": "br0"},
      {"dst": "default", "gateway": "10.0.0.1", "dev": "wlan0", "metric": 600}], "10.0.0.254"),
    ([{"dst": "default", "nexthops": [{"gateway": "172.16.0.1", "dev": "eth0"}]}], "172.16.0.1"),
    ([{"dst": "default", "dev": "ppp0", "scope": "link"}], None),
    ([{"dst": "default", "via": {"family": "inet6", "host": "fe80::1"}, "dev": "eth0"}], None),
    ([{"dst": "default", "gateway": "192.168.1.256", "dev": "eth0"}], None),
    ([], None),
]
VIA_IDS = ["via", "first-of-two", "nexthop", "no-via", "via-inet6", "bad", "none"]


class Env:
    def __init__(self):
        self.host = FakeHost()
        self.kernel = RouteKernel(self.host)
        self.kernel.links.add("awg0")
        self.core = core_over(self.host)
        self.stub = self.client()

    def client(self, cls="agent"):
        self.ip = InProc(self.core.dispatcher, client=cls, part=cls, via="core")
        self.ip.hello()
        return remote(route_api.Api, "route", self.ip)

    def routes(self, routes):
        self.host.on(DEFAULT, Done(0, json.dumps(routes), ""))

    def puts(self):
        return [c for c in self.host.commands() if c[:3] in (("ip", "rule", "add"), ("ip", "rule", "del"),
                                                              ("ip", "route", "replace"))]


@pytest.fixture
def env():
    return Env()


def test_the_reads_are_reads_and_the_put_is_an_act():
    ops = ops_of(route_api.Api, "route")
    assert {n: kind_of(ops[n]) for n in ("default_route", "default_devs", "gw_policy", "gw_policy_put")} == {
        "default_route": "read", "default_devs": "read", "gw_policy": "read", "gw_policy_put": "act"}


# ── маршруты scope link интерфейса ──────────────────────────────────────────

LINKED = ("ip", "-j", "route", "show", "dev", "end0", "scope", "link")


def test_link_routes_are_the_subnets_of_the_device_without_repeats(env):
    """Подсети маршрутов `scope link` интерфейса — то, что генератор обвязки
    шлюза кладёт в `lan4` (`ip -4 route show dev X scope link | awk '$1 ~ /\\//'`):
    только с длиной префикса, без повторов, в порядке ядра; не IPv4 и адреса
    без длины — мимо."""
    env.host.on(LINKED, Done(0, json.dumps([{"dst": "192.168.1.0/24", "dev": "end0"}, {"dst": "192.168.1.0/24"},
                                             {"dst": "10.42.0.0/16"}, {"dst": "10.0.0.7"}, {"dst": "fe80::/64"},
                                             {"dst": "bad/24"}, "мусор"]), ""))
    assert env.stub.link_routes("end0") == ("192.168.1.0/24", "10.42.0.0/16")
    assert env.host.commands() == [LINKED] and kind_of(ops_of(route_api.Api, "route")["link_routes"]) == "read"


@pytest.mark.parametrize("code", [1, 2], ids=["no-device", "empty-table"])
def test_a_device_the_kernel_does_not_know_has_no_link_routes(env, code):
    env.host.on(LINKED, Done(code, "", 'Cannot find device "end0"'))
    assert env.stub.link_routes("end0") == ()


def test_link_routes_stop_at_their_limit(env):
    from awgbot.core.route.model import LINK_ROUTES
    env.host.on(LINKED, Done(0, json.dumps([{"dst": f"10.{i // 256}.{i % 256}.0/24"} for i in range(LINK_ROUTES + 5)]), ""))
    assert len(env.stub.link_routes("end0")) == LINK_ROUTES


def test_link_routes_of_a_device_out_of_shape_never_reach_the_kernel(env):
    with pytest.raises(ValueError):
        env.stub.link_routes("end0; rm -rf /")
    assert env.host.commands() == []


# ── маршрут по умолчанию ─────────────────────────────────────────────────────

@pytest.mark.parametrize("routes, via", VIA_CASES, ids=VIA_IDS)
def test_the_router_is_taken_like_the_script_takes_it(env, routes, via):
    env.routes(routes)
    got = env.stub.default_route()
    assert got.via == via, got
    assert got.present is bool(routes), "маршрута нет вовсе — это не «нет шлюза»"


def test_device_and_router_come_from_one_question(env):
    env.routes([{"dst": "default", "gateway": "192.168.1.1", "dev": "br0"}])
    assert env.stub.default_route() == DefaultRoute(True, "br0", "192.168.1.1")
    assert env.host.commands() == [DEFAULT], env.host.commands()


def test_an_ipv6_first_router_ends_the_search(env):
    """Как VIA4 скрипта: первый шлюз не IPv4 — шлюза нет, следующие записи не
    смотрим (скрипт берёт первый и только его)."""
    env.routes([{"dst": "default", "via": {"family": "inet6", "host": "fe80::1"}, "dev": "eth0"},
                {"dst": "default", "gateway": "10.0.0.1", "dev": "wlan0"}])
    assert env.stub.default_route() == DefaultRoute(True, "eth0", None)


def test_a_device_out_of_shape_is_none(env):
    env.routes([{"dst": "default", "gateway": "192.168.1.1", "dev": "-x y"}])
    assert env.stub.default_route() == DefaultRoute(True, None, "192.168.1.1")


@pytest.mark.parametrize("answer, word, why", [
    (Done(0, "default via 192.168.1.1 dev eth0", ""), "failed", "output"),
    (Done(0, "[" + " " * OUT_MAX + "]", ""), "failed", "output"),
    (Done(1, "", "Cannot open netlink socket"), "failed", None),
    (ApiError("unavailable", {"cmd": "ip"}), "unavailable", None),
])
def test_a_route_that_cannot_be_read_is_a_refusal(env, answer, word, why):
    """«Не прочиталось» — отказ, а не «маршрута нет»: иначе агент решил бы,
    что у шлюза нет выхода, и перестраивал бы обвязку."""
    env.host.on(DEFAULT, answer)
    with pytest.raises(RemoteError) as ei:
        env.stub.default_route()
    assert ei.value.name == word and ei.value.data.get("why") == why, ei.value.data


# ── устройства всех маршрутов по умолчанию ──────────────────────────────────

def test_default_devs_are_the_devices_of_every_default_route(env):
    """Не первый маршрут, а все: у хоста с двумя выходами (основной и запасной
    с большей метрикой) внешних интерфейса два, и правило «частное — не в
    WAN» обязано назвать оба."""
    env.routes([{"dst": "default", "gateway": "203.0.113.1", "dev": "eth0"},
                {"dst": "default", "gateway": "10.0.0.1", "dev": "wwan0", "metric": 700},
                {"dst": "default", "dev": "eth0", "metric": 800}])
    assert env.stub.default_devs() == ("eth0", "wwan0")
    assert env.host.commands() == [DEFAULT], env.host.commands()


def test_default_devs_of_a_multipath_route_are_its_next_hops(env):
    env.routes([{"dst": "default", "nexthops": [{"gateway": "172.16.0.1", "dev": "eth0"},
                                                 {"gateway": "172.16.1.1", "dev": "eth1"}]}])
    assert env.stub.default_devs() == ("eth0", "eth1")


def test_default_devs_skip_names_out_of_shape_and_garbage(env):
    env.routes([{"dst": "default", "dev": "-x y"}, "мусор", {"dst": "default"}, {"dst": "default", "dev": 7},
                {"dst": "default", "dev": "ppp0"}])
    assert env.stub.default_devs() == ("ppp0",)


def test_no_default_route_is_an_empty_answer_not_a_refusal(env):
    env.routes([])
    assert env.stub.default_devs() == ()


def test_default_devs_stop_at_their_limit(env):
    from awgbot.core.route.model import DEFAULT_DEVS
    env.routes([{"dst": "default", "dev": f"eth{i}"} for i in range(DEFAULT_DEVS + 4)])
    assert len(env.stub.default_devs()) == DEFAULT_DEVS


@pytest.mark.parametrize("answer, word, why", [
    (Done(0, "default via 192.168.1.1 dev eth0", ""), "failed", "output"),
    (Done(1, "", "Cannot open netlink socket"), "failed", None),
    (ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}), "failed", "timeout"),
    (ApiError("unavailable", {"cmd": "ip"}), "unavailable", None),
])
def test_devices_that_cannot_be_read_are_a_refusal(env, answer, word, why):
    """«Не прочиталось» — отказ с именем программы, а не «внешних интерфейсов
    нет»: что делать с этим, решает вызывающий."""
    env.host.on(DEFAULT, answer)
    with pytest.raises(RemoteError) as ei:
        env.stub.default_devs()
    assert ei.value.name == word and ei.value.data.get("why") == why and ei.value.data.get("cmd") == "ip", ei.value.data


def test_default_devs_take_no_arguments(env):
    with pytest.raises(RemoteError) as ei:
        env.ip.call("route.default_devs", {"table": 100})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == []


# ── политика: чтение ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, mark", [("0x1", 1), ("0x1/0xff", 1), ("0x10/0x10", 16), ("1", 1), ("", 0),
                                       ("garbage", 0), (None, 0)])
def test_the_mark_of_a_rule_ignores_the_mask(raw, mark):
    assert fwmark_of({"fwmark": raw} if raw is not None else {}) == mark


def test_policy_reads_the_generator_rule_and_the_table_route(env):
    env.kernel.ip_rules = [dict(GEN_RULE)]
    env.kernel.ip_routes[TABLE] = [{"dst": "default", "dev": "awg0", "flags": []}]
    assert env.stub.gw_policy(TABLE, MARK, "awg0") == GwPolicy(True, True)
    assert env.stub.gw_policy(TABLE, MARK, "awg1") == GwPolicy(True, False), "маршрут в другой аплинк — не тот"


def test_a_masked_rule_with_the_same_mark_counts(env):
    env.kernel.ip_rules = [{"priority": 99, "src": "all", "fwmark": "0x1/0x1", "table": "100"}]
    assert env.stub.gw_policy(TABLE, MARK, "awg0").rule is True


@pytest.mark.parametrize("rule", [
    {"priority": 1, "src": "all", "fwmark": "0x2", "table": "100"},
    {"priority": 1, "src": "all", "fwmark": "0x1", "table": "101"},
    {"priority": 1, "src": "all", "table": "100"},
    {"priority": 1, "src": "all", "fwmark": "0x1", "table": "main"},
])
def test_other_marks_or_tables_are_not_the_policy(env, rule):
    env.kernel.ip_rules = [rule]
    assert env.stub.gw_policy(TABLE, MARK, "awg0").rule is False


def test_a_table_the_kernel_never_had_is_no_route_not_a_refusal(env):
    """`ip route show table N` пустой таблицы — код 2 у iproute2: «маршрута
    нет», а не сбой, иначе политика не доставлялась бы никогда."""
    assert TABLE not in env.kernel.ip_routes
    assert env.stub.gw_policy(TABLE, MARK, "awg0") == GwPolicy(False, False)


def test_rules_that_cannot_be_read_are_a_refusal(env):
    env.host.on(RULES, Done(1, "", "RTNETLINK answers: Operation not permitted"))
    with pytest.raises(RemoteError) as ei:
        env.stub.gw_policy(TABLE, MARK, "awg0")
    assert ei.value.name == "failed", ei.value


# ── политика: доставка ───────────────────────────────────────────────────────

def test_put_brings_both_parts_in_the_generator_form(env):
    got = env.stub.gw_policy_put(TABLE, MARK, "awg0")
    assert got == GwPolicy(True, True)
    assert env.puts() == [("ip", "rule", "add", "fwmark", "1", "lookup", "100"),
                          ("ip", "route", "replace", "default", "dev", "awg0", "table", "100")], env.puts()
    assert env.kernel.rule_lines() == [("1", "100")], "правило с маской — генератор его не узнает"
    assert env.kernel.route_dev(TABLE) == "awg0"


def test_put_never_takes_the_generator_rule_down(env):
    """Образа у core нет: правило генератора без маски — не «чужое»."""
    env.kernel.ip_rules = [dict(GEN_RULE)]
    assert env.stub.gw_policy_put(TABLE, MARK, "awg0") == GwPolicy(False, True)
    assert not [c for c in env.host.commands() if c[:3] == ("ip", "rule", "del")], env.host.commands()
    assert env.kernel.ip_rules == [GEN_RULE], "правило генератора тронули"


def test_a_repeat_put_changes_nothing(env):
    env.stub.gw_policy_put(TABLE, MARK, "awg0")
    before = len(env.puts())
    assert env.stub.gw_policy_put(TABLE, MARK, "awg0") == GwPolicy(False, False)
    assert len(env.puts()) == before and len(env.kernel.ip_rules) == 1, env.kernel.ip_rules


def test_put_moves_the_table_route_to_the_named_uplink(env):
    env.kernel.links.add("awg1")
    env.stub.gw_policy_put(TABLE, MARK, "awg0")
    assert env.stub.gw_policy_put(TABLE, MARK, "awg1") == GwPolicy(False, True)
    assert env.kernel.route_dev(TABLE) == "awg1"


def test_a_refused_part_is_false_and_logged_not_raised(env, caplog):
    """Аплинка нет в ядре — маршрут не встаёт; правило при этом ставится, а
    ответ говорит правду о каждой части. Следующий тик спросит снова."""
    caplog.set_level("WARNING", logger="awgbot.core")
    assert env.stub.gw_policy_put(TABLE, MARK, "awg9") == GwPolicy(True, False)
    assert any("маршрут в awg9" in r.getMessage() for r in caplog.records), [r.getMessage() for r in caplog.records]
    env.host.on(("ip", "rule", "add"), Done(2, "", "RTNETLINK answers: Operation not permitted"))
    env.kernel.ip_rules = []
    assert env.stub.gw_policy_put(TABLE, MARK, "awg0") == GwPolicy(False, True)


def test_put_runs_inside_the_apply_class(env):
    env.stub.gw_policy_put(TABLE, MARK, "awg0")
    runs = [e for e in env.host.events if e.kind == "run"]
    assert {e.timeout for e in runs if e.argv[1] != "-j"} == {PUT_S}
    assert {e.timeout for e in runs if e.argv[1] == "-j"} == {READ_S}


@pytest.mark.parametrize("params", [
    {"table": 0, "mark": 1, "uplink": "awg0"},
    {"table": 0xFFFF, "mark": 1, "uplink": "awg0"},
    {"table": 100, "mark": 0, "uplink": "awg0"},
    {"table": 100, "mark": 1, "uplink": "-x"},
    {"table": 100, "mark": 1, "uplink": ""},
])
@pytest.mark.parametrize("method", ["route.gw_policy", "route.gw_policy_put"])
def test_arguments_out_of_the_contract_never_reach_the_kernel(env, method, params):
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == [], env.host.commands()


@pytest.mark.parametrize("cls", ["guest", "cli", "open"])
@pytest.mark.parametrize("method, params", [("route.default_route", {}), ("route.default_devs", {}),
                                            ("route.gw_policy", {"table": 100, "mark": 1, "uplink": "awg0"}),
                                            ("route.gw_policy_put", {"table": 100, "mark": 1, "uplink": "awg0"})])
def test_other_classes_have_none_of_these_operations(env, cls, method, params):
    env.client(cls)
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "unknown_op", ei.value
    assert env.host.events == []


# ── фасад агента ─────────────────────────────────────────────────────────────

@pytest.fixture
def gw(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", False)
    core_inproc.route.links.add("awg0")
    return core_inproc


@pytest.mark.parametrize("routes, via", VIA_CASES, ids=VIA_IDS)
def test_the_facade_gives_the_router_as_before(gw, routes, via):
    from awgbot.infra import gwguard
    gw.host.on(DEFAULT, Done(0, json.dumps(routes), ""))
    assert gwguard.default_route_via() == (via or "")


def test_the_facade_default_route_is_one_question_for_device_and_router(gw):
    from awgbot.infra import gwguard
    gw.host.on(DEFAULT, Done(0, json.dumps([{"dst": "default", "gateway": "192.168.1.1", "dev": "br0"}]), ""))
    assert gwguard.default_route() == {"present": True, "dev": "br0", "via": "192.168.1.1"}
    assert gw.calls == ["route.default_route"], gw.calls
    assert gwguard.default_route_dev() == "br0"
    gw.host.on(DEFAULT, Done(0, json.dumps([{"dst": "default", "dev": "ppp0"}]), ""))
    assert gwguard.default_route() == {"present": True, "dev": "ppp0", "via": ""}
    gw.host.on(DEFAULT, Done(0, "[]", ""))
    assert gwguard.default_route() == {"present": False, "dev": "", "via": ""}
    assert gwguard.default_route_dev() == "" and gwguard.default_route_via() == ""


def test_the_facade_default_route_that_cannot_be_read_is_empty(gw):
    from awgbot.infra import gwguard
    gw.host.on(DEFAULT, Done(1, "", "boom"))
    assert gwguard.default_route() == {"present": False, "dev": "", "via": ""}


def test_the_facade_policy_and_its_repair(gw):
    from awgbot.infra import gwguard
    assert gwguard.uplink_policy("awg0") == {"rule": False, "route": False}
    assert gwguard.uplink_policy_ensure("awg0") == ["правило по метке", "маршрут в аплинк"]
    assert gwguard.uplink_policy("awg0") == {"rule": True, "route": True}
    assert gwguard.uplink_policy_ensure("awg0") == [], "второй вызов ничего не ставит"
    assert gw.route.rule_lines() == [("1", "100")]


def test_the_facade_repair_keeps_the_generator_rule(gw):
    from awgbot.infra import gwguard
    gw.route.ip_rules = [dict(GEN_RULE)]
    assert gwguard.uplink_policy_ensure("awg0") == ["маршрут в аплинк"]
    assert gw.route.ip_rules == [GEN_RULE] and not [c for c in gw.host.commands() if c[:3] == ("ip", "rule", "del")]


def test_the_facade_without_an_uplink_or_core_answers_nothing_quietly(gw):
    from awgbot.infra import gwguard
    assert gwguard.uplink_policy("") == {"rule": False, "route": False}
    assert gwguard.uplink_policy_ensure("") == []
    gw.host.on(RULES, Done(1, "", "boom"))
    assert gwguard.uplink_policy("awg0") == {"rule": False, "route": False}
    assert gwguard.uplink_policy_ensure("awg0") == [], "политику не прочитать — ничего не ставить вслепую"
    assert not [c for c in gw.host.commands() if c[:3] == ("ip", "rule", "add")]


def test_the_policy_read_with_both_its_programs_fits_in_its_time_class(env):
    """`gw_policy` — две программы по сроку чтения (правила и маршрут таблицы):
    класс операции — «применение», иначе срок вызова обрывал бы ответ ядра."""
    from awgbot.common import timeouts
    from awgbot.proto.ops import time_ms
    env.kernel.ip_rules = [dict(GEN_RULE)]
    env.kernel.ip_routes[TABLE] = [{"dst": "default", "dev": "awg0", "flags": []}]
    env.stub.gw_policy(TABLE, MARK, "awg0")
    spent = sum(e.timeout for e in env.host.events if e.kind == "run")
    ceiling = time_ms(ops_of(route_api.Api, "route")["gw_policy"])
    assert ceiling == timeouts.CLASS_MS["apply"], ceiling
    assert spent > timeouts.CLASS_MS["read"] / 1000, "программы укладываются в чтение — проверка ни о чём"
    assert spent < ceiling / 1000, f"сроки программ {spent} с — не меньше потолка операции"
