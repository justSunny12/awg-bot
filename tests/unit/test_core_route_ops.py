"""Модуль core/route: маркировка VPN-транзита — исполнение команд на хосте.

Проверяется над подставным хостом и ядром таблицы транзита в памяти
(`tests/corekit.py`: `FakeHost`, `RouteKernel`): что оказалось в таблице, что
принято и с каким поколением, какие операции ушли ядру и в каком порядке.

Цена ошибки: правка, которая стирает наученное резолвером (состав набора
назначений), — трафик профиля к спискам доменов идёт мимо шлюза, пока не
истекут записи в кэшах устройств; принятый образ, который в ядро не встал, —
такт «сверяет» с тем, чего нет, и маркировка не вернётся; лишняя операция на
повтор — переставленная таблица каждую минуту. Прежняя обвязка (ipset,
iptables), снятая раньше, чем встала новая таблица, — окно без маркировки у
всех профилей; снятая шире своего — чужие правила mangle хоста пропали;
не принятая — наученное прежними наборами потеряно при обновлении.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route import ops as route_ops
from awgbot.core.route.model import Members, Rule, SetState, State
from awgbot.core.route.ops import LEARNED_EVERY_S, LEARNED_MAX_AGE_S, Route
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import (MANGLE, NFT_LOAD, ROUTE_LIST, FakeHost, RouteKernel, core_over, legacy_clamp,
                           legacy_hook)

pytestmark = pytest.mark.unit

RESOURCE = "route.table"
LINK = "awglink"
NET = "10.8.1.0/24"
FW_IPT_LIST = ("iptables", "-w", "2", "-S", "FORWARD")
RT_RULE = "-A AWGBOT_RT -m set --match-set rt_src_u2 src -m set --match-set vpn_u2 dst -j MARK --set-xmark 0x1/0x1"


class _Rt:
    """Core над подставным хостом и ядром транзита; принятое — в `root/desired`,
    состояние модуля (снимок наученного) — в `root`. `again()` — новый процесс
    core над тем же каталогом и тем же ядром (перезапуск core, не хоста)."""

    def __init__(self, root: Path, host=None, kernel=None):
        self.root = root
        self.host = host or FakeHost()
        self.kernel = kernel or RouteKernel(self.host)
        self.core = core_over(self.host, str(root / "desired"))
        self.link = InProc(self.core.dispatcher, client="agent", part="agent", via="core")
        self.link.hello()
        self.api = remote(route_api.Api, "route", self.link)

    def again(self):
        return _Rt(self.root, self.host, self.kernel)

    @property
    def learned_path(self):
        return str(self.root / "route-learned.json")

    def held(self):
        path = self.root / "desired" / f"{RESOURCE}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def gen(self):
        held = self.held()
        return 0 if held is None else held["gen"]

    def loads(self):
        return [e.stdin.decode("ascii") for e in self.host.events if e.kind == "run" and e.argv == NFT_LOAD]

    def mark(self):
        """Отметка в журнале хоста: что случилось после неё — `since()`."""
        return len(self.host.events)

    def since(self, n):
        return self.host.events[n:]

    def profile(self, n=2, devices=("10.8.1.5",)):
        """Профиль целиком так, как его ставит сверка бота: набор назначений,
        набор устройств, правило."""
        self.api.dst_ensure(f"vpn_u{n}")
        self.api.src_put(f"rt_src_u{n}", tuple(devices))
        return self


@pytest.fixture
def rt(tmp_path):
    return _Rt(tmp_path)


def _rules(*ns):
    return tuple(Rule(f"rt_src_u{n}", f"vpn_u{n}") for n in ns)


def _snapshot(rt, sets, at=None):
    """Снимок наученного на диске хоста — как его оставил прежний процесс."""
    body = {"at": time.time() if at is None else at, "sets": sets}
    rt.host.write(rt.learned_path, json.dumps(body).encode("ascii"), mode=0o600)


# ── команды: возврат, принятое, одна операция ────────────────────────────────
def test_dst_ensure_creates_the_set_once(rt):
    assert rt.api.dst_ensure("vpn_u2") is True
    assert rt.kernel.sets == {"vpn_u2": []}, rt.kernel.sets
    assert rt.held()["body"]["dst"] == ["vpn_u2"] and rt.gen() == 1, rt.held()
    assert len(rt.loads()) == 1, rt.loads()
    n = rt.mark()
    assert rt.api.dst_ensure("vpn_u2") is False
    assert rt.since(n) == [], f"повтор тронул хост: {rt.since(n)}"
    assert rt.gen() == 1


def test_first_command_reads_the_kernel_then_applies_one_operation(rt):
    """Таблицы ещё нет: чтение (код 1 — не отказ) и одна операция с таблицей целиком."""
    rt.api.dst_ensure("vpn_u2")
    cmds = [c for c in rt.host.commands() if c[0] == "nft"]
    assert cmds == [ROUTE_LIST, NFT_LOAD], cmds
    ev = next(e for e in rt.host.events if e.argv == NFT_LOAD)
    assert 0 < ev.timeout < timeouts.CLASS_MS["apply"] / 1000, ev.timeout
    assert ev.env == {}


def test_src_put_sets_members_and_repeat_in_other_order_is_nothing(rt):
    assert rt.api.src_put("rt_src_u2", ("10.8.1.6", "10.8.1.5")) is True
    assert rt.kernel.members("rt_src_u2") == ["10.8.1.5", "10.8.1.6"]
    assert rt.held()["body"]["src"] == {"rt_src_u2": ["10.8.1.5", "10.8.1.6"]}
    n = rt.mark()
    assert rt.api.src_put("rt_src_u2", ("10.8.1.5", "10.8.1.6", "10.8.1.5")) is False
    assert rt.since(n) == []


def test_src_put_replaces_members_and_empty_keeps_the_set(rt):
    rt.api.src_put("rt_src_u2", ("10.8.1.5", "10.8.1.6"))
    assert rt.api.src_put("rt_src_u2", ("10.8.1.9",)) is True
    assert rt.kernel.members("rt_src_u2") == ["10.8.1.9"], "старые устройства остались в наборе"
    assert rt.api.src_put("rt_src_u2", ()) is True
    assert rt.kernel.sets["rt_src_u2"] == [], rt.kernel.sets


def test_set_del_of_a_missing_set_is_nothing(rt):
    n = rt.mark()
    assert rt.api.set_del("vpn_u9") is False
    assert rt.since(n) == []


def test_set_del_removes_the_set_from_the_kernel(rt):
    rt.profile(2)
    rt.api.dst_ensure("vpn_u7")
    assert rt.api.set_del("vpn_u7") is True
    assert "vpn_u7" not in rt.kernel.sets and "vpn_u7" not in rt.held()["body"]["dst"], rt.kernel.sets
    assert rt.loads()[-1].splitlines()[-1] == "delete set inet awg_bot_route vpn_u7", rt.loads()[-1]


@pytest.mark.parametrize("name", ["vpn_u2", "rt_src_u2"])
def test_set_del_under_a_rule_is_invalid_in_use_and_host_untouched(rt, name):
    rt.profile(2)
    rt.api.rules_put(_rules(2), 1)
    gen, n = rt.gen(), rt.mark()
    with pytest.raises(RemoteError) as ei:
        rt.api.set_del(name)
    assert ei.value.name == "invalid" and ei.value.data.get("why") == "in_use", ei.value
    assert rt.since(n) == [] and rt.gen() == gen
    assert name in rt.kernel.sets


def test_rules_put_marks_and_repeat_is_nothing(rt):
    rt.profile(2)
    assert rt.api.rules_put(_rules(2), 1) is True
    assert rt.kernel.rules("rt_marking") == [("mark", "rt_src_u2", "vpn_u2", 1)], rt.kernel.chains
    n = rt.mark()
    assert rt.api.rules_put(_rules(2, 2), 1) is False, "дубль правила — уже не тот же образ"
    assert rt.since(n) == []


def test_rules_put_with_another_mark_is_a_change(rt):
    rt.profile(2)
    rt.api.rules_put(_rules(2), 1)
    assert rt.api.rules_put(_rules(2), 2) is True
    assert rt.kernel.rules("rt_marking") == [("mark", "rt_src_u2", "vpn_u2", 2)]


@pytest.mark.parametrize("rule, why", [
    (Rule("rt_src_u2", "vpn_u9"), "rule_dst"),
    (Rule("rt_src_u9", "vpn_u2"), "rule_src"),
    (Rule("vpn_u2", "vpn_u2"), "rule_src"),
    (Rule("rt_src_u2", "rt_src_u2"), "rule_dst"),
])
def test_rule_on_a_missing_or_wrong_kind_set_is_invalid(rt, rule, why):
    rt.profile(2)
    gen, n = rt.gen(), rt.mark()
    with pytest.raises(RemoteError) as ei:
        rt.api.rules_put((rule,), 1)
    assert ei.value.name == "invalid" and ei.value.data.get("why") == why, ei.value
    assert rt.since(n) == [] and rt.gen() == gen, "негодный образ дошёл до хоста"


@pytest.mark.parametrize("call", [
    lambda api: api.dst_ensure("vpn u2"), lambda api: api.dst_ensure("set"),
    lambda api: api.src_put("2rt", ("10.8.1.5",)), lambda api: api.set_del("vpn;x"),
    lambda api: api.rules_put((Rule("rt_src_u2", "mark"),), 1),
    lambda api: api.rules_put((Rule("rt src", "vpn_u2"),), 1),
], ids=["dst-space", "dst-word", "src-digit", "del-semicolon", "rule-word", "rule-space"])
def test_name_out_of_shape_is_invalid_shape_before_the_host(rt, call):
    with pytest.raises(RemoteError) as ei:
        call(rt.api)
    assert ei.value.name == "invalid" and ei.value.data.get("why") == "shape", ei.value
    assert rt.host.events == [], rt.host.commands()


def test_hooks_put_switches_marking_on_and_off_keeping_sets_and_rules(rt):
    rt.profile(2)
    rt.api.rules_put(_rules(2), 1)
    assert rt.api.hooks_put((NET,)) is True
    assert rt.kernel.rules("prerouting") == [("hook", NET, "rt_marking")]
    n = rt.mark()
    assert rt.api.hooks_put((NET, NET)) is False
    assert [e for e in rt.since(n) if e.argv[0] == "nft"] == []
    assert rt.api.hooks_put(()) is True
    assert rt.kernel.rules("prerouting") == [], "маркировка не выключилась"
    assert rt.kernel.rules("rt_marking") and set(rt.kernel.sets) == {"vpn_u2", "rt_src_u2"}


def test_clamp_add_once_per_link(rt):
    assert rt.api.clamp_add(LINK) is True
    assert rt.kernel.rules("forward") == [("clamp", LINK)]
    n = rt.mark()
    assert rt.api.clamp_add(LINK) is False
    assert rt.since(n) == []
    assert rt.api.clamp_add("awglink2") is True
    assert rt.kernel.rules("forward") == [("clamp", LINK), ("clamp", "awglink2")]


def test_every_change_is_one_operation_and_one_generation(rt):
    steps = [lambda: rt.api.dst_ensure("vpn_u2"), lambda: rt.api.src_put("rt_src_u2", ("10.8.1.5",)),
             lambda: rt.api.rules_put(_rules(2), 1), lambda: rt.api.clamp_add(LINK),
             lambda: rt.api.hooks_put((NET,)), lambda: rt.api.hooks_put(())]
    for i, step in enumerate(steps, 1):
        assert step() is True
        assert rt.gen() == i and len(rt.loads()) == i, (i, rt.gen(), len(rt.loads()))


# ── наученное не теряется ────────────────────────────────────────────────────
def test_learned_addresses_survive_every_edit(rt):
    """Резолвер наполнил набор назначений — ни одна правка образа его не трогает:
    ни устройства, ни правила, ни рубильник, ни подрезка, ни второй профиль с
    его снятием."""
    rt.profile(2)
    learned = ["198.51.100.7", "198.51.100.8"]
    rt.kernel.learn("vpn_u2", *learned)
    edits = [
        ("src_put", lambda: rt.api.src_put("rt_src_u2", ("10.8.1.5", "10.8.1.9"))),
        ("rules_put", lambda: rt.api.rules_put(_rules(2), 1)),
        ("hooks_put", lambda: rt.api.hooks_put((NET,))),
        ("clamp_add", lambda: rt.api.clamp_add(LINK)),
        ("второй профиль", lambda: rt.profile(7, ("10.8.1.70",))),
        ("правило второго", lambda: rt.api.rules_put(_rules(2, 7), 1)),
        ("снятие правила", lambda: rt.api.rules_put(_rules(2), 1)),
        ("снятие наборов", lambda: (rt.api.set_del("vpn_u7"), rt.api.set_del("rt_src_u7"))),
        ("выключение", lambda: rt.api.hooks_put(())),
    ]
    for what, edit in edits:
        edit()
        assert rt.kernel.members("vpn_u2") == learned, f"{what} стёр наученное: {rt.kernel.sets}"
    assert set(rt.kernel.sets) == {"vpn_u2", "rt_src_u2"}


# ── отказы ядра ──────────────────────────────────────────────────────────────
def test_nft_failure_keeps_the_accepted_image_and_the_next_command_applies_again(rt):
    rt.api.dst_ensure("vpn_u2")
    rt.host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule: No buffer space available"))
    with pytest.raises(RemoteError) as ei:
        rt.api.src_put("rt_src_u2", ("10.8.1.5",))
    assert ei.value.name == "failed" and ei.value.data.get("cmd") == "nft", ei.value
    assert rt.gen() == 1 and "rt_src_u2" not in rt.held()["body"]["src"], "не вставший образ принят"
    assert rt.api.state().sets == (SetState("vpn_u2", 0, True),)
    rt.host.on(NFT_LOAD, rt.kernel.nft_load)
    assert rt.api.src_put("rt_src_u2", ("10.8.1.5",)) is True, "повтор не вставшего образа — «нечего менять»"
    assert rt.kernel.members("rt_src_u2") == ["10.8.1.5"] and rt.gen() == 2


def test_operation_rejected_by_the_kernel_changes_nothing(rt):
    """Ядро отвергло операцию (подставное — как настоящее — целиком): таблица
    прежняя, образ прежний."""
    rt.profile(2)
    rt.kernel.chains["rt_marking"]["hook"] = "prerouting"     # цепочку кто-то пересоздал с хуком
    before = (dict(rt.kernel.sets), rt.kernel.rules("rt_marking"))
    with pytest.raises(RemoteError) as ei:
        rt.api.rules_put(_rules(2), 1)
    assert ei.value.name == "failed", ei.value
    assert (dict(rt.kernel.sets), rt.kernel.rules("rt_marking")) == before
    assert rt.held()["body"]["rules"] == []


def test_missing_nft_is_unavailable_and_nothing_is_accepted(rt):
    rt.host.on(ROUTE_LIST, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(RemoteError) as ei:
        rt.api.dst_ensure("vpn_u2")
    assert (ei.value.name, ei.value.data) == ("unavailable", {"cmd": "nft"}), ei.value
    assert rt.held() is None


@pytest.mark.parametrize("out", ["garbage", '{"nftables": 5}', "[]"])
def test_unreadable_kernel_answer_is_failed_output_and_nothing_is_accepted(rt, out):
    rt.host.on(ROUTE_LIST, Done(0, out, ""))
    with pytest.raises(RemoteError) as ei:
        rt.api.dst_ensure("vpn_u2")
    assert (ei.value.name, ei.value.data) == ("failed", {"cmd": "nft", "why": "output"}), ei.value
    assert rt.held() is None and rt.loads() == []


def test_other_list_error_is_failed_with_the_code(rt):
    rt.host.on(ROUTE_LIST, Done(2, "", "Error: syntax"))
    with pytest.raises(RemoteError) as ei:
        rt.api.state()
    assert ei.value.name == "failed" and ei.value.data.get("code") == 2, ei.value


# ── чтения ───────────────────────────────────────────────────────────────────
def test_state_without_the_table(rt):
    assert rt.api.state() == State(False, (), 0, (), ())
    assert rt.host.commands() == [ROUTE_LIST]


def test_state_reports_what_the_kernel_holds(rt):
    rt.profile(2, ("10.8.1.5", "10.8.1.6"))
    rt.api.rules_put(_rules(2), 1)
    rt.api.hooks_put((NET,))
    rt.api.clamp_add(LINK)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    assert rt.api.state() == State(True, (SetState("rt_src_u2", 2, False), SetState("vpn_u2", 1, True)),
                                   1, (NET,), (LINK,)), rt.api.state()


def test_state_reads_the_kernel_not_the_image(rt):
    """Состояние — со слов ядра: снятый руками переход видно сразу."""
    rt.profile(2)
    rt.api.rules_put(_rules(2), 1)
    rt.api.hooks_put((NET,))
    rt.kernel.chains["prerouting"]["rules"].clear()
    assert rt.api.state().hooks == ()


def test_members_of_named_sets_and_missing_ones_are_left_out(rt):
    rt.profile(2, ("10.8.1.6", "10.8.1.5"))
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    got = rt.api.members(("rt_src_u2", "vpn_u9", "vpn_u2"))
    assert got == (Members("rt_src_u2", ("10.8.1.5", "10.8.1.6")), Members("vpn_u2", ("198.51.100.7",))), got


def test_members_without_the_table_are_empty(rt):
    assert rt.api.members(("vpn_u2",)) == ()


@pytest.mark.parametrize("client", ["guest", "cli", "open"])
@pytest.mark.parametrize("op, params", [("route.state", {}), ("route.dst_ensure", {"name": "vpn_u2"}),
                                        ("route.hooks_put", {"subnets": [NET]})])
def test_route_does_not_exist_for_other_classes(tmp_path, client, op, params):
    """Гость (бот второй стороны в зоне резерва), открытие резерва и терминал
    к таблице транзита хоста не ходят: отказ как у несуществующей операции."""
    host = FakeHost()
    RouteKernel(host)
    ip = InProc(core_over(host, str(tmp_path / "desired")).dispatcher, client=client, part=client, via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call(op, params)
    assert ei.value.name == "unknown_op", ei.value
    assert host.events == [], f"класс {client} исполнил {op}"


# ── старт ────────────────────────────────────────────────────────────────────
def _route_events(events):
    """События хоста от модуля транзита: чтение прежних блокировок модулем
    `fw` на старте и в такте — не его."""
    return [e for e in events if e.argv != FW_IPT_LIST]


def test_restore_without_an_image_touches_nothing(rt):
    rt.core.restore()
    assert _route_events(rt.host.events) == [], rt.host.commands()


def _built(rt):
    rt.profile(2, ("10.8.1.5",))
    rt.api.rules_put(_rules(2), 1)
    rt.api.hooks_put((NET,))
    rt.api.clamp_add(LINK)
    return rt


def test_restore_after_reboot_puts_the_table_and_the_learned_back(rt):
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7", "198.51.100.8")
    rt.core.stop()
    rt.kernel.reboot()
    again = rt.again()
    again.core.restore()
    assert again.api.state() == State(True, (SetState("rt_src_u2", 1, False), SetState("vpn_u2", 2, True)),
                                      1, (NET,), (LINK,)), again.api.state()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7", "198.51.100.8"], "наученное не вернулось"


def test_restore_over_a_standing_table_keeps_what_the_resolver_learned_since(rt):
    """Перезапуск одного core (таблица в ядре стоит): адреса, наученные после
    снимка, не стираются операцией старта."""
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.core.stop()
    rt.kernel.learn("vpn_u2", "198.51.100.9")
    rt.again().core.restore()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7", "198.51.100.9"], rt.kernel.sets


def test_snapshot_older_than_a_week_is_not_returned(rt):
    _built(rt)
    _snapshot(rt, {"vpn_u2": ["198.51.100.7"]}, at=time.time() - LEARNED_MAX_AGE_S - 60)
    rt.kernel.reboot()
    rt.again().core.restore()
    assert rt.kernel.table and rt.kernel.sets["vpn_u2"] == [], "адреса недельной давности вернулись в набор"


def test_snapshot_within_a_week_is_returned(rt):
    _built(rt)
    _snapshot(rt, {"vpn_u2": ["198.51.100.7"]}, at=time.time() - LEARNED_MAX_AGE_S + 3600)
    rt.kernel.reboot()
    rt.again().core.restore()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"]


@pytest.mark.parametrize("raw", [b"{not json", b"[]", b'{"at": "x", "sets": {}}', b'{"sets": {}}',
                                 b'{"at": 1e18, "sets": 5}'])
def test_broken_snapshot_is_empty_with_one_warning(rt, raw, caplog):
    """Снимок не читается — таблица встаёт с пустыми наборами, и об этом одна
    строка в журнал: без снимка транзит после перезагрузки «холодный», пока
    резолвер не переспросит каждый домен, и узнать об этом больше неоткуда."""
    _built(rt)
    rt.host.write(rt.learned_path, raw)
    rt.kernel.reboot()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.again().core.restore()
    assert rt.kernel.table and rt.kernel.sets["vpn_u2"] == [], rt.kernel.sets
    warn = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warn) == 1 and "снимок" in warn[0].getMessage(), caplog.text


def test_snapshot_entries_of_another_shape_are_skipped_quietly(rt, caplog):
    """Снимок читается, но состав набора записан не списком — набор пропущен,
    остальное возвращено; это не «снимок не прочитан»."""
    _built(rt)
    rt.host.write(rt.learned_path, b'{"at": 1e18, "sets": {"vpn_u2": "198.51.100.7"}}')
    rt.kernel.reboot()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.again().core.restore()
    assert rt.kernel.table and rt.kernel.sets["vpn_u2"] == [], rt.kernel.sets
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_missing_snapshot_is_quietly_empty(rt, caplog):
    """Снимка ещё нет (первый старт) — это норма, не повод для предупреждения."""
    _built(rt)
    rt.kernel.reboot()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.again().core.restore()
    assert rt.kernel.table and rt.kernel.sets["vpn_u2"] == []
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_snapshot_names_out_of_shape_are_not_returned(rt):
    _built(rt)
    _snapshot(rt, {"vpn_u2": ["198.51.100.7"], "set": ["1.1.1.1"], "x y": ["1.1.1.2"]})
    rt.kernel.reboot()
    rt.again().core.restore()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"]
    assert set(rt.kernel.sets) == {"vpn_u2", "rt_src_u2"}


def test_snapshot_with_a_bad_address_does_not_break_the_table(rt, caplog):
    """Адрес не по форме в снимке — вернуть наученное не вышло (строка в
    журнал), но таблица стоит: до текста операции он не дошёл."""
    _built(rt)
    _snapshot(rt, {"vpn_u2": ["198.51.100.7", "1.2.3.4 }; flush ruleset; {"]})
    rt.kernel.reboot()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.again().core.restore()
    assert rt.kernel.table and rt.kernel.rules("prerouting"), "таблица не встала"
    assert not any("flush ruleset" in t for t in rt.loads()), "строка снимка дошла до текста nft"


def test_failure_to_return_the_learned_is_a_log_line_and_the_table_stands(rt, caplog):
    _built(rt)
    _snapshot(rt, {"vpn_u2": ["198.51.100.7"]})
    rt.kernel.reboot()

    def load(argv, stdin):
        if stdin.startswith(b"add element"):
            return Done(1, "", "Error: Could not process rule: No buffer space available")
        return rt.kernel.nft_load(argv, stdin)
    rt.host.on(NFT_LOAD, load)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.again().core.restore()                                 # без исключения
    assert rt.kernel.table and rt.kernel.rules("rt_marking") and rt.kernel.sets["vpn_u2"] == []
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "наученные" in warn[0].getMessage(), caplog.text


def test_restore_failure_of_nft_is_raised(rt):
    """Таблица на старте не встала — отказ поднимается (процесс пишет его в
    журнал, такт вернёт таблицу)."""
    _built(rt)
    rt.kernel.reboot()
    rt.host.on(NFT_LOAD, Done(1, "", "Error: x"))
    with pytest.raises(ApiError) as ei:
        rt.again().core.restore()
    assert ei.value.name == "failed"


def test_broken_accepted_image_reads_as_none(rt, caplog):
    _built(rt)
    path = rt.root / "desired" / f"{RESOURCE}.json"
    path.write_text(json.dumps({"gen": 4, "body": {"mark": 1, "dst": ["mark"]}}))
    rt.kernel.reboot()
    again = rt.again()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        again.core.restore()
    assert not rt.kernel.table, "по битому образу что-то поставлено"
    assert any(r.levelno == logging.ERROR and "транзита" in r.getMessage() for r in caplog.records), caplog.text


# ── такт ─────────────────────────────────────────────────────────────────────
def _route(rt, now):
    """Исполнитель над тем же хостом и каталогом с подставными часами."""
    desired = Desired(rt.root / "desired")
    desired.open()
    return Route(rt.host, desired, rt.root, clock=lambda: now[0])


def test_check_without_an_image_touches_nothing(rt):
    rt.core.check()
    assert _route_events(rt.host.events) == [], rt.host.commands()


def test_check_when_everything_matches_does_not_touch_the_kernel(rt):
    """Сошедшаяся таблица: такт читает ядро один раз и ничего не ставит. Первый
    такт после включения маркировки — свои разовые дела (уборка прежней
    обвязки, её ведёт такт), поэтому мерится второй."""
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.core.check()
    n = rt.mark()
    rt.core.check()
    assert [e.argv for e in _route_events(rt.since(n)) if e.kind == "run"] == [ROUTE_LIST], rt.since(n)
    assert NFT_LOAD not in [e.argv for e in rt.since(n)], "сошедшаяся таблица переставлена"


def _shape(state):
    """Строение таблицы со слов ядра: состав наборов назначений не в счёт —
    его ведёт резолвер."""
    return State(state.table, tuple(SetState(s.name, 0 if s.learned else s.count, s.learned) for s in state.sets),
                 state.rules, state.hooks, state.clamps)


@pytest.mark.parametrize("spoil", [
    lambda k: k.chains["prerouting"]["rules"].clear(),
    lambda k: k.chains["forward"]["rules"].clear(),
    lambda k: k.chains["rt_marking"]["rules"].clear(),
    lambda k: k.sets["rt_src_u2"].append("10.8.1.200"),
    lambda k: k.sets["rt_src_u2"].clear(),
    lambda k: k.sets.pop("rt_src_u2"),
    lambda k: k.sets.pop("vpn_u2"),
    lambda k: k.chains["prerouting"]["rules"].append(("hook", "10.99.0.0/16", "rt_marking")),
], ids=["hooks-flushed", "clamp-flushed", "rules-flushed", "foreign-device", "devices-flushed",
        "src-deleted", "dst-deleted", "foreign-hook"])
def test_check_returns_every_kind_of_divergence(rt, spoil):
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    want = _shape(rt.api.state())
    spoil(rt.kernel)
    assert _shape(rt.api.state()) != want, "порча не видна в ядре — тест ничего не проверяет"
    rt.core.check()
    got = rt.api.state()
    assert _shape(got) == want, f"такт не вернул таблицу: {got}"


def test_check_keeps_the_learned_while_returning(rt):
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.kernel.chains["prerouting"]["rules"].clear()
    rt.core.check()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"], "возврат таблицы стёр наученное"


def test_check_after_the_table_was_deleted_returns_it_and_the_learned(rt):
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.core.stop()
    rt.kernel.reboot()                                            # `nft delete table` руками
    rt.core.check()
    assert rt.kernel.table and rt.kernel.rules("prerouting") == [("hook", NET, "rt_marking")]
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"], "наученное не вернулось"


def test_check_writes_the_snapshot_not_more_often_than_every_interval(rt):
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    now = [10_000.0]
    route = _route(rt, now)

    def writes():
        return [e for e in rt.host.events if e.kind == "write" and e.path == rt.learned_path]
    route.check()
    assert len(writes()) == 1, "первый такт не сохранил наученное"
    body = json.loads(writes()[0].data)
    assert body == {"at": 10_000.0, "sets": {"vpn_u2": ["198.51.100.7"]}}, body
    assert writes()[0].mode == 0o600
    now[0] += LEARNED_EVERY_S - 1
    route.check()
    assert len(writes()) == 1, "снимок раньше срока"
    now[0] += 1
    rt.kernel.learn("vpn_u2", "198.51.100.8")
    route.check()
    assert len(writes()) == 2
    assert json.loads(writes()[1].data)["sets"] == {"vpn_u2": ["198.51.100.7", "198.51.100.8"]}


def test_check_that_returns_the_table_does_not_overwrite_the_snapshot(rt):
    """Таблицу снесли: в ядре пусто — снимок с наученным не должен смениться пустым."""
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    now = [10_000.0]
    route = _route(rt, now)
    route.stop()
    rt.kernel.reboot()
    n = rt.mark()
    route.check()
    assert [e for e in rt.since(n) if e.kind == "write"] == [], rt.since(n)
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"]


# ── остановка ────────────────────────────────────────────────────────────────
def test_stop_writes_the_learned_of_destination_sets_only(rt):
    _built(rt)
    rt.api.dst_ensure("vpn_u7")
    rt.kernel.learn("vpn_u2", "198.51.100.8", "198.51.100.7")
    rt.core.stop()
    f = rt.host.files[rt.learned_path]
    body = json.loads(f.data)
    assert body["sets"] == {"vpn_u2": ["198.51.100.7", "198.51.100.8"], "vpn_u7": []}, body
    assert abs(body["at"] - time.time()) < 60 and f.mode == 0o600


def test_stop_without_an_image_touches_nothing(rt):
    rt.core.stop()
    assert rt.host.events == []


def test_stop_without_the_table_keeps_the_old_snapshot(rt):
    _built(rt)
    _snapshot(rt, {"vpn_u2": ["198.51.100.7"]})
    rt.kernel.reboot()
    n = rt.mark()
    rt.core.stop()
    assert [e for e in rt.since(n) if e.kind == "write"] == []


def test_stop_write_failure_is_a_log_line(rt, caplog, monkeypatch):
    _built(rt)

    def write(path, data, *, mode=0o600):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(rt.host, "write", write)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.core.stop()
    assert any(r.levelno == logging.WARNING and "не сохранены" in r.getMessage() for r in caplog.records), caplog.text


# ── перезапуск core ──────────────────────────────────────────────────────────
def test_restart_keeps_the_image_and_repeats_touch_nothing(rt):
    _built(rt)
    again = rt.again()
    n = again.mark()
    assert again.api.dst_ensure("vpn_u2") is False
    assert again.api.src_put("rt_src_u2", ("10.8.1.5",)) is False
    assert again.api.rules_put(_rules(2), 1) is False
    assert again.api.clamp_add(LINK) is False
    assert [e for e in again.since(n) if e.argv[:1] == ("nft",)] == [], again.since(n)
    assert again.api.src_put("rt_src_u2", ("10.8.1.6",)) is True and again.gen() == 6, again.gen()


# ── потоки ───────────────────────────────────────────────────────────────────
def test_parallel_edits_of_different_sets_are_all_kept(rt):
    """Сверка бота правит профили из нескольких потоков: ни одна правка не
    потеряна, каждая — своей целой операцией."""
    n = 12
    errors = []

    def work(i):
        try:
            rt.api.dst_ensure(f"vpn_u{i}")
            rt.api.src_put(f"rt_src_u{i}", (f"10.8.1.{i + 10}",))
        except Exception as e:                                     # noqa: BLE001 — в отчёт теста
            errors.append(e)
    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads), "правки повисли"
    assert errors == [], errors
    body = rt.held()["body"]
    assert sorted(body["dst"]) == sorted(f"vpn_u{i}" for i in range(n)), body
    assert body["src"] == {f"rt_src_u{i}": [f"10.8.1.{i + 10}"] for i in range(n)}, body
    assert rt.gen() == 2 * n
    assert set(rt.kernel.sets) == {*(f"vpn_u{i}" for i in range(n)), *(f"rt_src_u{i}" for i in range(n))}
    assert all(t.startswith("add table inet awg_bot_route\n") for t in rt.loads()), "операции перемешаны"


# ── прежняя обвязка: принятие наученного ─────────────────────────────────────
def _legacy(tmp_path, **kw):
    host = FakeHost()
    kernel = RouteKernel(host, **kw)
    return _Rt(tmp_path, host, kernel)


def test_dst_ensure_takes_the_learned_of_the_old_ipset_with_the_same_name(tmp_path):
    rt = _legacy(tmp_path, ipsets={"vpn_u2": ["198.51.100.50", "198.51.100.52/32", "203.0.113.0/24", "garbage",
                                              "198.51.100.51 timeout 300", "fd00::1"],
                                   "vpn_u7": ["198.51.100.70"]})
    assert rt.api.dst_ensure("vpn_u2") is True
    assert rt.kernel.members("vpn_u2") == ["198.51.100.50", "198.51.100.51", "198.51.100.52"], \
        f"подсети и мусор — мимо, адреса — в набор: {rt.kernel.sets}"
    # прежний vpn_u7 читается (без него не узнать, что общее для всех), но в таблицу не идёт:
    # такого набора в образе нет
    assert "vpn_u7" not in rt.kernel.sets, f"прежний набор чужого профиля поставлен в таблицу: {rt.kernel.sets}"
    assert rt.loads()[-1] == ("add element inet awg_bot_route vpn_u2 "
                              "{ 198.51.100.50, 198.51.100.51, 198.51.100.52 }\n"), rt.loads()[-1]


def test_dst_ensure_merges_the_old_ipset_and_the_snapshot(tmp_path):
    rt = _legacy(tmp_path, ipsets={"vpn_u2": ["198.51.100.50"]})
    _snapshot(rt, {"vpn_u2": ["198.51.100.7", "198.51.100.50"], "vpn_u7": ["198.51.100.70"]})
    rt.api.dst_ensure("vpn_u2")
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7", "198.51.100.50"]
    assert "vpn_u7" not in rt.kernel.sets


def test_dst_ensure_of_a_standing_set_does_not_read_the_old_ipset(tmp_path):
    rt = _legacy(tmp_path, ipsets={"vpn_u2": ["198.51.100.50"]})
    rt.api.dst_ensure("vpn_u2")
    n = rt.mark()
    rt.api.dst_ensure("vpn_u2")
    assert rt.since(n) == []


def test_src_put_does_not_take_the_old_ipset(tmp_path):
    """Устройства — из базы бота, не из прежнего набора: удалённое устройство
    не должно вернуться в маркировку."""
    rt = _legacy(tmp_path, ipsets={"rt_src_u2": ["10.8.1.99"]})
    rt.api.src_put("rt_src_u2", ("10.8.1.5",))
    assert rt.kernel.members("rt_src_u2") == ["10.8.1.5"]


def test_no_ipset_on_the_host_is_quiet(tmp_path, caplog):
    rt = _legacy(tmp_path)
    rt.host.on(("ipset", "save"), ApiError("unavailable", {"cmd": "ipset"}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.dst_ensure("vpn_u2") is True
    assert rt.kernel.sets == {"vpn_u2": []}
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_ipset_save_failure_is_a_log_line_and_the_set_is_created(tmp_path, caplog):
    rt = _legacy(tmp_path, ipsets={"vpn_u2": ["198.51.100.50"]})
    rt.host.on(("ipset", "save"), Done(2, "", "ipset v7.19: Kernel error received: Operation not permitted"))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.dst_ensure("vpn_u2") is True
    assert rt.kernel.sets == {"vpn_u2": []} and rt.gen() == 1
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1, caplog.text


# Прежде набор назначений был у каждого профиля свой и вмещал общий список вместе с личным;
# теперь общий список учится в один набор. Общее всех прежних наборов — это и есть общий список.
COMMON = ["198.51.100.1", "198.51.100.2"]


def _two_old_profiles(tmp_path):
    """Прежние наборы двух профилей: общий список у обоих, у каждого — своё личное."""
    return _legacy(tmp_path, ipsets={"vpn_u2": [*COMMON, "198.51.100.20"],
                                     "vpn_u7": ["198.51.100.70", *COMMON, "198.51.100.71/32"],
                                     "rt_src_u2": ["10.8.1.5"], "vpn_domains": ["198.51.100.99"]})


def test_the_common_of_all_old_sets_goes_to_the_set_without_a_namesake(tmp_path):
    """Общий набор (`vpn_base`) прежнего тёзки не имеет — ему достаётся то, что
    было во ВСЕХ прежних наборах назначений: общий список. Иначе после
    обновления общий список транзита «остыл» бы у всех, пока резолвер не
    переспросит каждый домен; а личное одного профиля в общем наборе метило бы
    трафик всех."""
    rt = _two_old_profiles(tmp_path)
    assert rt.api.dst_ensure("vpn_base") is True
    assert rt.kernel.members("vpn_base") == COMMON, \
        f"в общий набор ушло не общее всех прежних наборов: {rt.kernel.sets}"


def test_a_namesake_takes_its_old_set_without_the_common(tmp_path):
    """Одноимённому набору — его прежний состав без общего: общее теперь живёт
    в общем наборе, а набор профиля — только его личный список."""
    rt = _two_old_profiles(tmp_path)
    rt.api.dst_ensure("vpn_u2")
    rt.api.dst_ensure("vpn_u7")
    assert rt.kernel.members("vpn_u2") == ["198.51.100.20"], rt.kernel.sets
    assert rt.kernel.members("vpn_u7") == ["198.51.100.70", "198.51.100.71"], rt.kernel.sets


def test_sets_of_other_shape_are_not_read_as_old_destination_sets(tmp_path):
    """Набор устройств и чужой набор хоста в общее не входят: прочитай их — пересечение
    опустело бы (общего с набором устройств нет), и общий набор встал бы пустым."""
    rt = _two_old_profiles(tmp_path)
    rt.api.dst_ensure("vpn_base")
    saved = {c[2] for c in rt.host.commands() if c[:2] == ("ipset", "save")}
    assert saved == {"vpn_u2", "vpn_u7"}, f"прочитаны не прежние наборы назначений: {saved}"


def test_a_single_old_set_is_all_common(tmp_path):
    """Прежний набор один — отличить общее от личного не по чему: всё — общему
    набору, одноимённому ничего (иначе одни и те же адреса легли бы дважды)."""
    rt = _legacy(tmp_path, ipsets={"vpn_u2": ["198.51.100.20", "198.51.100.1"]})
    rt.api.dst_ensure("vpn_base")
    rt.api.dst_ensure("vpn_u2")
    assert rt.kernel.members("vpn_base") == ["198.51.100.1", "198.51.100.20"], rt.kernel.sets
    assert rt.kernel.members("vpn_u2") == [], rt.kernel.sets


@pytest.mark.parametrize("answer", [Done(0, "", ""), Done(0, "vpn_domains\nf2b-sshd\n", ""),
                                    Done(1, "", "ipset v7.19: Kernel error received: Address family not supported"),
                                    ApiError("unavailable", {"cmd": "ipset"})],
                         ids=["no-sets", "foreign-only", "no-module", "no-ipset"])
def test_no_old_sets_or_no_ipset_is_quiet_and_the_set_stands_empty(tmp_path, caplog, answer):
    rt = _legacy(tmp_path)
    rt.host.on(("ipset", "list", "-n"), answer)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.dst_ensure("vpn_base") is True
    assert rt.kernel.sets == {"vpn_base": []}, rt.kernel.sets
    assert [c for c in rt.host.commands() if c[:2] == ("ipset", "save")] == [], "читаются наборы, которых нет"
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_an_unreadable_old_set_does_not_turn_a_personal_list_into_the_common_one(tmp_path):
    """Один из прежних наборов не прочитался (`ipset save` отказал): общее
    всех наборов по одному оставшемуся — это его личный список целиком, и в
    общем наборе он метил бы трафик ВСЕХ профилей. Неполное чтение общего не
    даёт."""
    rt = _two_old_profiles(tmp_path)
    good = rt.kernel.ipset_save
    rt.host.on(("ipset", "save"), lambda argv, stdin: Done(1, "", "ipset v7.19: Kernel error received")
               if argv[2] == "vpn_u2" else good(argv, stdin))
    rt.api.dst_ensure("vpn_base")
    assert "198.51.100.70" not in rt.kernel.members("vpn_base"), \
        f"личное профиля 7 ушло в общий набор: {rt.kernel.members('vpn_base')}"


def test_a_destination_set_deleted_by_hand_comes_back_with_its_learned(rt):
    """Набор назначений удалили руками, таблица стоит: такт возвращает набор и
    наученное в него со снимка — иначе домены профиля шли бы мимо шлюза, пока
    резолвер не переспросит каждый."""
    rt.api.dst_ensure("vpn_u2")
    rt.api.dst_ensure("vpn_u7")
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.kernel.learn("vpn_u7", "198.51.100.70")
    rt.core.stop()
    del rt.kernel.sets["vpn_u2"]                                  # `nft delete set` руками
    rt.kernel.learn("vpn_u7", "198.51.100.71")
    rt.core.check()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"], f"наученное не вернулось: {rt.kernel.sets}"
    assert rt.kernel.members("vpn_u7") == ["198.51.100.70", "198.51.100.71"], \
        "стоящий набор потерял выученное после снимка"


def test_sweep_drops_old_sets_by_name_pattern_only(tmp_path):
    """Снятие прежних наборов ipset — по шаблону имён транзита (`vpn_u<N>`,
    `rt_src_u<N>`, их `_tmp`, пробный набор): похожие имена чужих наборов
    (файервол, списки, ручные) хоста не трогаются."""
    from awgbot.core.route import legacy
    host = FakeHost()
    ours = ["vpn_u2", "vpn_u17", "rt_src_u2", "rt_src_u17", "vpn_u2_tmp", "rt_src_u17_tmp", "awgbot_rt_probe",
            "vpn_u1234567890"]
    kernel = RouteKernel(host, ipsets={name: [] for name in (*ours, *FOREIGN_SETS)})
    legacy.drop_sets(host, 5.0)
    assert set(kernel.ipsets) == set(FOREIGN_SETS), f"сняты не те наборы: {kernel.ipsets}"
    n = len(host.events)
    legacy.drop_sets(host, 5.0)
    assert [e.argv for e in host.events[n:] if e.argv[:2] == ("ipset", "destroy")] == [], "повтор снимает ещё что-то"


# ── прежняя обвязка: снятие ──────────────────────────────────────────────────
FOREIGN_PRE = ["-A PREROUTING -s 10.8.1.0/24 -j ACCEPT", "-A PREROUTING -i eth0 -j MARK --set-xmark 0x2/0x2",
               "-A PREROUTING -s 10.8.1.0/24 -i awg0 -j CONNMARK --restore-mark --nfmask 0xffffffff --ctmask 0xffffffff"]
FOREIGN_FWD = ["-A FORWARD -o eth9 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1300",
               legacy_clamp("awgother")]


# наборы ipset хоста, похожие на прежние, но не наши: файервол, списки шлюза, ручные
FOREIGN_SETS = ("vpn_domains", "vpn_u", "vpn_u2_old", "rt_src_all", "my_vpn_u3", "f2b-sshd", "vpn_u12345678901")


def _old(tmp_path):
    """Хост после обновления: прежняя обвязка транзита стоит целиком, с дублем
    перехода и чужими правилами рядом."""
    return _legacy(tmp_path,
                   ipsets={"vpn_u2": ["198.51.100.50"], "rt_src_u2": ["10.8.1.5"], "vpn_u2_tmp": [],
                           "rt_src_u2_tmp": [], "awgbot_rt_probe": [], "vpn_u9": ["198.51.100.90"],
                           **{name: [] for name in FOREIGN_SETS}},
                   prerouting=[legacy_hook(NET), FOREIGN_PRE[0], legacy_hook(NET), *FOREIGN_PRE[1:],
                               legacy_hook("10.9.0.0/24")],
                   mangle_forward=[legacy_clamp(LINK), *FOREIGN_FWD, legacy_clamp(LINK)],
                   rt_chain=[RT_RULE])


def _ready(rt):
    rt.profile(2)
    rt.api.rules_put(_rules(2), 1)
    rt.api.clamp_add(LINK)
    return rt


def _legacy_cmds(rt, n=0):
    """Команды прежней обвязки, кроме чтения наборов ipset (`list`, `save`): они ничего не меняют."""
    return [e.argv for e in rt.since(n) if e.kind == "run" and e.argv[0] in ("iptables", "ipset")
            and e.argv[1] not in ("save", "list")]


def test_old_wiring_stays_until_marking_is_switched_on(tmp_path):
    """Наборы, правила, подрезка в новой таблице — а маркировки в ней ещё нет:
    прежнюю снимать рано."""
    rt = _ready(_old(tmp_path))
    assert _legacy_cmds(rt) == [], _legacy_cmds(rt)
    assert rt.kernel.rt_chain == [RT_RULE] and legacy_hook(NET) in rt.kernel.prerouting


def test_switching_marking_on_sweeps_the_old_wiring_and_only_it(tmp_path):
    """Включили маркировку — прежнюю обвязку снимает первый же такт (команда её
    не трогает: уборка не ограничена числом вызовов, а у команды класс
    «применение»), и снимает только её."""
    rt = _ready(_old(tmp_path))
    assert rt.api.hooks_put((NET,)) is True
    rt.core.check()
    assert rt.kernel.prerouting == FOREIGN_PRE, f"переходы сняты не те: {rt.kernel.prerouting}"
    assert rt.kernel.rt_chain is None, "цепочка AWGBOT_RT осталась"
    assert rt.kernel.mangle_forward == FOREIGN_FWD, f"подрезки сняты не те: {rt.kernel.mangle_forward}"
    # прежние наборы транзита сносятся по шаблону имени — и тот, которого нет в образе (vpn_u9:
    # профиль без личного списка), тоже; похожие чужие стоят
    assert set(rt.kernel.ipsets) == set(FOREIGN_SETS), f"наборы ipset сняты не те: {rt.kernel.ipsets}"


def test_sweep_goes_after_the_table_by_the_event_log(tmp_path):
    rt = _ready(_old(tmp_path))
    n = rt.mark()
    rt.api.hooks_put((NET,))
    rt.core.check()
    cmds = [e.argv for e in rt.since(n) if e.kind == "run"]
    first_load = cmds.index(NFT_LOAD)
    first_del = next(i for i, c in enumerate(cmds) if c[:6] == (*MANGLE, "-D"))
    assert first_load < first_del, f"прежнее снято раньше, чем встала маркировка: {cmds}"


def test_sweep_order_hooks_then_chain_then_clamps_then_ipsets(tmp_path):
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put((NET,))
    n = rt.mark()
    rt.core.check()
    stages = []
    for c in (c for c in _legacy_cmds(rt, n) if c != FW_IPT_LIST):     # чтение прежних блокировок — модуль fw
        if c[0] == "ipset":
            stage = "ipset"
        elif c[5:7] in (("-D", "PREROUTING"), ("-S", "PREROUTING")):
            stage = "hooks"
        elif c[5] in ("-F", "-X"):
            stage = "chain " + c[5]
        else:
            stage = "clamps"
        if not stages or stages[-1] != stage:
            stages.append(stage)
    assert stages == ["hooks", "chain -F", "chain -X", "clamps", "ipset"], stages


def test_sweep_happens_once_per_process(tmp_path):
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put((NET,))
    rt.core.check()
    rt.kernel.prerouting.append(legacy_hook(NET))
    n = rt.mark()
    rt.api.hooks_put((NET, "10.9.0.0/24"))
    rt.api.hooks_put((NET,))
    rt.core.check()
    mine = [c for c in _legacy_cmds(rt, n) if c != FW_IPT_LIST]
    assert mine == [], mine


def test_sweep_after_restart_with_the_same_hooks(tmp_path):
    """Обновление поверх уже работающей таблицы: команда та же (`false`), но
    прежняя обвязка этой жизнью процесса ещё не снята."""
    rt = _ready(_legacy(tmp_path))
    rt.api.hooks_put((NET,))
    rt.kernel.prerouting.append(legacy_hook(NET))
    rt.kernel.rt_chain = [RT_RULE]
    again = rt.again()
    assert again.api.hooks_put((NET,)) is False
    again.core.check()
    assert rt.kernel.prerouting == [] and rt.kernel.rt_chain is None, rt.kernel.prerouting


def test_sweep_failure_warns_and_retries_with_the_next_tick(tmp_path, caplog):
    """Уборка такта не прошла (замок xtables) — одна строка в журнал, маркировка
    в новой таблице стоит, следующий такт пробует снова."""
    rt = _ready(_old(tmp_path))
    lock = Done(4, "", "Another app is currently holding the xtables lock")
    rt.host.on((*MANGLE, "-S", "PREROUTING"), lock)
    assert rt.api.hooks_put((NET,)) is True
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.core.check()
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "прежняя обвязка" in warn[0].getMessage(), caplog.text
    assert rt.kernel.rules("prerouting"), "маркировка не включена"
    rt.host.on((*MANGLE, "-S", "PREROUTING"), rt.kernel.iptables)
    rt.core.check()
    assert rt.kernel.rt_chain is None and rt.kernel.prerouting == FOREIGN_PRE, "повтор снятия не случился"


def test_switch_off_takes_down_only_the_old_hooks(tmp_path):
    """Выключение маркировки (деградация: шлюз непроходим) сразу после
    обновления: прежние переходы iptables в `AWGBOT_RT` тоже обязаны перестать
    метить — иначе трафик включённых устройств по-прежнему уходит в лежащий
    шлюз, а выключение для того и нужно, чтобы он пошёл обычным путём.
    Снимаются только переходы (все копии, любой подсети); цепочка, подрезки,
    наборы ipset и чужие правила — на месте: их уберёт уборка, когда маркировка
    встанет в новой таблице."""
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put(())
    assert rt.kernel.prerouting == FOREIGN_PRE, f"прежние переходы не сняты или снято чужое: {rt.kernel.prerouting}"
    assert rt.kernel.rt_chain == [RT_RULE], "цепочка AWGBOT_RT снята при выключении"
    assert rt.kernel.mangle_forward == [legacy_clamp(LINK), *FOREIGN_FWD, legacy_clamp(LINK)], rt.kernel.mangle_forward
    assert "vpn_u2" in rt.kernel.ipsets and "rt_src_u2" in rt.kernel.ipsets, "прежние наборы сняты при выключении"
    touched = {c[5:7] for c in _legacy_cmds(rt)}
    assert touched == {("-S", "PREROUTING"), ("-D", "PREROUTING")}, _legacy_cmds(rt)


def test_failed_switch_on_does_not_sweep(tmp_path):
    rt = _ready(_old(tmp_path))
    rt.host.on(NFT_LOAD, Done(1, "", "Error: x"))
    with pytest.raises(RemoteError):
        rt.api.hooks_put((NET,))
    rt.core.check()                                              # и такт: маркировки в принятом нет
    assert [c for c in _legacy_cmds(rt) if c != FW_IPT_LIST] == [], "маркировка не встала, а прежняя снята"
    assert rt.kernel.rt_chain == [RT_RULE]


def test_no_iptables_and_no_ipset_is_quiet(tmp_path, caplog):
    rt = _ready(_legacy(tmp_path))
    for prefix in ((*MANGLE, "-S", "PREROUTING"), (*MANGLE, "-D"), (*MANGLE, "-F"), (*MANGLE, "-X"),
                   ("ipset", "destroy"), ("ipset", "save"), ("ipset", "list")):
        rt.host.on(prefix, ApiError("unavailable", {"cmd": prefix[0]}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.hooks_put((NET,)) is True
        rt.core.check()                                          # уборку ведёт такт
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text
    assert [c for c in rt.host.commands() if c[:2] == ("ipset", "destroy")] == [], \
        "ipset нет — а снятие всё равно пробует наборы"
    assert [c for c in rt.host.commands() if c[0] == "iptables" and c != FW_IPT_LIST and c[5] != "-S"] == [], \
        "iptables нет — а снятие всё равно пробует цепочки"


def test_sweep_waits_for_the_table_to_stand_after_restart(tmp_path):
    """Перезапуск core, а таблица на старте не встала (nft отказал): команда
    рубильника та же — `false`, хост не тронут, но и новой маркировки в ядре
    нет. Снять прежнюю обвязку сейчас — окно без маркировки у всех профилей
    до такта, который вернёт таблицу."""
    rt = _ready(_legacy(tmp_path))
    rt.api.hooks_put((NET,))
    rt.kernel.reboot()
    rt.kernel.prerouting.append(legacy_hook(NET))
    rt.kernel.rt_chain = [RT_RULE]
    again = rt.again()
    good = rt.kernel.nft_load
    rt.host.on(NFT_LOAD, Done(1, "", "Error: x"))
    with pytest.raises(ApiError):
        again.core.restore()
    rt.host.on(NFT_LOAD, good)
    again.api.hooks_put((NET,))
    assert not rt.kernel.table or rt.kernel.rules("prerouting"), "проверка ниже имеет смысл только без таблицы"
    assert rt.kernel.rt_chain == [RT_RULE] and legacy_hook(NET) in rt.kernel.prerouting, \
        "прежняя маркировка снята, а новой в ядре нет"


def test_apply_and_read_timeouts_are_below_their_classes():
    assert 0 < route_ops.APPLY_S < timeouts.CLASS_MS["apply"] / 1000
    assert 0 < route_ops.READ_S < timeouts.CLASS_MS["read"] / 1000


# ── прежняя обвязка: повтор уборки тактом, снятие переходов при выключении ───
_LOCK = Done(4, "", "Another app is currently holding the xtables lock")


def test_a_failed_sweep_at_switch_on_is_retried_by_the_tick(tmp_path, caplog):
    """Уборка при включении не прошла (замок xtables): повтор не ждёт
    следующего включения — его может и не быть (рубильник уже стоит, сверка
    больше `hooks_put` не зовёт). Такт убирает прежнее сам, как только замок
    свободен; до тех пор прежняя маркировка метила бы и тех, кому транзит
    выключили после обновления."""
    rt = _ready(_old(tmp_path))
    rt.host.on((*MANGLE, "-S", "PREROUTING"), _LOCK)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.hooks_put((NET,)) is True
    assert rt.kernel.rt_chain == [RT_RULE], "уборка прошла при занятом замке — тест ничего не проверяет"
    rt.core.check()                                              # замок всё ещё занят — снова не вышло
    assert rt.kernel.rt_chain == [RT_RULE]
    rt.host.on((*MANGLE, "-S", "PREROUTING"), rt.kernel.iptables)
    rt.core.check()
    assert rt.kernel.rt_chain is None and rt.kernel.prerouting == FOREIGN_PRE, "такт не повторил уборку"
    assert set(rt.kernel.ipsets) == set(FOREIGN_SETS), rt.kernel.ipsets
    n = rt.mark()
    rt.kernel.prerouting.append(legacy_hook(NET))
    rt.core.check()
    assert [c for c in _legacy_cmds(rt, n) if c != FW_IPT_LIST] == [], "уборка после удачной повторяется каждым тактом"


def test_the_tick_does_not_sweep_while_marking_is_off(tmp_path):
    """Маркировка в новой таблице не включена — прежняя обвязка работает и
    нужна: такт её не трогает."""
    rt = _ready(_old(tmp_path))
    rt.core.check()
    mine = [c for c in _legacy_cmds(rt) if c != FW_IPT_LIST]      # чтение прежних блокировок — модуль fw, не он
    assert mine == [], mine
    assert rt.kernel.rt_chain == [RT_RULE] and legacy_hook(NET) in rt.kernel.prerouting


def test_the_tick_does_not_sweep_while_the_marking_has_not_stood_up_in_the_kernel(tmp_path):
    """Образ с маркировкой есть, а в ядре таблицу снесли: такт её возвращает и
    в тот же такт прежнюю обвязку не снимает (не видел своей маркировки в ядре
    до возврата); снимет следующий."""
    rt = _ready(_old(tmp_path))
    rt.host.on((*MANGLE, "-S", "PREROUTING"), _LOCK)
    rt.api.hooks_put((NET,))
    rt.host.on((*MANGLE, "-S", "PREROUTING"), rt.kernel.iptables)
    rt.kernel.reboot()
    rt.kernel.prerouting[:0] = [legacy_hook(NET)]
    rt.kernel.rt_chain = [RT_RULE]
    rt.core.check()
    assert rt.kernel.table and rt.kernel.rt_chain == [RT_RULE], "прежнее снято в такте, вернувшем таблицу"
    rt.core.check()
    assert rt.kernel.rt_chain is None, "следующий такт не снял прежнее"


def test_switch_off_after_the_sweep_does_not_call_iptables(tmp_path):
    """Прежняя обвязка уже убрана этой жизнью процесса — выключение iptables не
    зовёт (правила, поставленные позже руками, — чужие)."""
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put((NET,))
    rt.core.check()
    rt.kernel.prerouting.append(legacy_hook(NET))
    n = rt.mark()
    rt.api.hooks_put(())
    assert _legacy_cmds(rt, n) == [], _legacy_cmds(rt, n)


def test_a_lock_taken_in_the_middle_of_the_sweep_does_not_count_it_as_done(tmp_path, caplog):
    """Замок xtables занят на снятии правила (`-D` принимает любой код: «правила
    нет» — тоже ответ): занятый замок за «правила нет» не принимается — уборка не
    считается сделанной, и такт её повторяет."""
    rt = _ready(_old(tmp_path))
    rt.host.on((*MANGLE, "-D"), _LOCK)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.hooks_put((NET,)) is True
        rt.core.check()                                           # уборку ведёт такт
    warn = [r for r in caplog.records if r.levelno == logging.WARNING and "обвязка транзита" in r.getMessage()]
    assert len(warn) == 1 and "busy" in warn[0].getMessage(), caplog.text
    assert rt.kernel.rt_chain == [RT_RULE] and legacy_hook(NET) in rt.kernel.prerouting
    rt.host.on((*MANGLE, "-D"), rt.kernel.iptables)
    rt.core.check()
    assert rt.kernel.rt_chain is None and rt.kernel.prerouting == FOREIGN_PRE, "такт не повторил уборку"


def test_a_locked_unhook_warns_and_the_next_switch_off_retries(tmp_path, caplog):
    rt = _ready(_old(tmp_path))
    rt.host.on((*MANGLE, "-S", "PREROUTING"), _LOCK)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert rt.api.hooks_put(()) is False, "отказ снятия переходов сорвал команду"
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "переходы" in warn[0].getMessage(), caplog.text
    assert legacy_hook(NET) in rt.kernel.prerouting
    rt.host.on((*MANGLE, "-S", "PREROUTING"), rt.kernel.iptables)
    rt.api.hooks_put(())
    assert rt.kernel.prerouting == FOREIGN_PRE, "повторное выключение не сняло прежние переходы"


def test_switch_off_without_iptables_is_quiet(tmp_path, caplog):
    rt = _ready(_legacy(tmp_path))
    rt.host.on((*MANGLE, "-S", "PREROUTING"), ApiError("unavailable", {"cmd": "iptables"}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.api.hooks_put(())
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


# ── прежние наборы ipset: читаются один раз ──────────────────────────────────
def _ipset_reads(rt, n=0):
    return [e.argv for e in rt.since(n) if e.kind == "run" and e.argv[:2] in (("ipset", "list"), ("ipset", "save"))]


def test_old_ipsets_are_read_once_per_process_not_per_new_set(tmp_path):
    """Обновление: сверка заводит наборы назначений один за другим. Прежде
    каждый новый набор заново перечитывал ВСЕ прежние наборы ipset —
    квадратичное число запусков на хосте с сотней профилей. Читаются они один
    раз; делёж общего и личного от этого не меняется."""
    rt = _two_old_profiles(tmp_path)
    for name in ("vpn_u2", "vpn_u7", "vpn_base"):
        rt.api.dst_ensure(name)
    reads = _ipset_reads(rt)
    assert reads.count(("ipset", "list", "-n")) == 1, reads
    assert sorted(c[2] for c in reads if c[1] == "save") == ["vpn_u2", "vpn_u7"], reads
    assert rt.kernel.members("vpn_u2") == ["198.51.100.20"] and rt.kernel.members("vpn_base") == COMMON


def test_old_ipsets_are_not_read_after_the_sweep(tmp_path):
    """Прежняя обвязка снята — прежних наборов нет, и новый набор их не ищет."""
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put((NET,))
    rt.core.check()
    assert rt.kernel.rt_chain is None, "такт не убрал прежнюю обвязку — тест ни о чём"
    n = rt.mark()
    rt.api.dst_ensure("vpn_u5")
    assert _ipset_reads(rt, n) == [], _ipset_reads(rt, n)


def test_learned_of_old_sets_splits_common_and_personal():
    from awgbot.core.route import legacy
    old = {"vpn_u2": ["198.51.100.1", "198.51.100.20"], "vpn_u7": ["198.51.100.1", "198.51.100.70"]}
    assert legacy.learned(old, ["vpn_base", "vpn_u2", "vpn_u7", "vpn_u9"]) == {
        "vpn_base": ["198.51.100.1"], "vpn_u2": ["198.51.100.20"], "vpn_u7": ["198.51.100.70"],
        "vpn_u9": ["198.51.100.1"]}


def test_learned_with_an_unread_old_set_has_no_common():
    """Отметка «прочитаны не все» (ключ `""`): общего нет — личное
    единственного прочитанного профиля не уходит в общий набор; одноимённый
    получает свой прежний состав целиком."""
    from awgbot.core.route import legacy
    old = {"vpn_u2": ["198.51.100.1", "198.51.100.20"], "": []}
    assert legacy.learned(old, ["vpn_base", "vpn_u2"]) == {"vpn_u2": ["198.51.100.1", "198.51.100.20"]}


@pytest.mark.parametrize("old", [{}, {"": []}], ids=["nothing", "only-unread"])
def test_learned_of_nothing_is_nothing(old):
    from awgbot.core.route import legacy
    assert legacy.learned(old, ["vpn_base", "vpn_u2"]) == {}


def test_old_sets_mark_an_unreadable_set_with_the_empty_key(tmp_path):
    from awgbot.core.route import legacy
    rt = _two_old_profiles(tmp_path)
    good = rt.kernel.ipset_save
    rt.host.on(("ipset", "save"), lambda argv, stdin: Done(1, "", "ipset: Kernel error received")
               if argv[2] == "vpn_u7" else good(argv, stdin))
    got = legacy.old_sets(rt.host, 4.0)
    assert got == {"vpn_u2": [*COMMON, "198.51.100.20"], "": []}, got


# ── пределы: число наборов, снимок наученного ────────────────────────────────
def test_sets_beyond_the_limit_are_refused_and_nothing_is_touched(rt, monkeypatch):
    """Агент шлёт наборы с новыми именами без конца: предел числа наборов —
    отказ `limit`, хост и принятое не тронуты. Без предела каждая правка
    переписывала бы всё растущий образ, а ответ состояния перестал бы
    пролезать в кадр — транзит стал бы нечитаемым."""
    monkeypatch.setattr(route_ops, "SETS", 3)
    rt.api.dst_ensure("vpn_u1")
    rt.api.src_put("rt_src_u1", ("10.8.1.5",))
    rt.api.dst_ensure("vpn_u2")
    gen, n = rt.gen(), rt.mark()
    for call in (lambda: rt.api.dst_ensure("vpn_u3"), lambda: rt.api.src_put("rt_src_u3", ("10.8.1.6",))):
        with pytest.raises(RemoteError) as ei:
            call()
        assert (ei.value.name, ei.value.data) == ("limit", {"why": "sets", "max": 3}), ei.value
    assert rt.since(n) == [] and rt.gen() == gen, "команда сверх предела тронула хост или принятое"
    assert rt.api.src_put("rt_src_u1", ("10.8.1.7",)) is True, "правка существующего набора на пределе отказала"


def test_over_the_limit_a_shrinking_or_same_size_edit_still_passes(rt, monkeypatch):
    """Предел снизили (или образ старше предела): правки, которые наборов не
    прибавляют, идут — иначе образ сверх предела нельзя было бы и уменьшить."""
    for i in (1, 2, 3):
        rt.api.dst_ensure(f"vpn_u{i}")
    monkeypatch.setattr(route_ops, "SETS", 2)
    assert rt.api.set_del("vpn_u3") is True
    with pytest.raises(RemoteError):
        rt.api.dst_ensure("vpn_u4")


def test_a_snapshot_over_the_total_is_trimmed_per_set_with_one_warning(rt, monkeypatch, caplog):
    """Наученного больше, чем снимок вправе вместить: каждый набор урезается до
    равной доли, строка в журнал. Снимок обязан читаться обратно — иначе
    после перезагрузки не вернулось бы ничего."""
    monkeypatch.setattr(route_ops, "LEARNED_TOTAL", 4)
    for n in (1, 2, 3):
        rt.api.dst_ensure(f"vpn_u{n}")
        rt.kernel.learn(f"vpn_u{n}", *(f"198.51.{n}.{i}" for i in range(1, 4)))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.core.stop()
    body = json.loads(rt.host.files[rt.learned_path].data)
    assert {k: len(v) for k, v in body["sets"].items()} == {"vpn_u1": 1, "vpn_u2": 1, "vpn_u3": 1}, body
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "снимок" in warn[0].getMessage(), caplog.text


def test_a_snapshot_within_the_total_is_written_whole_and_quietly(rt, monkeypatch, caplog):
    monkeypatch.setattr(route_ops, "LEARNED_TOTAL", 4)
    rt.api.dst_ensure("vpn_u1")
    rt.kernel.learn("vpn_u1", *(f"198.51.1.{i}" for i in range(1, 5)))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.core.stop()
    assert len(json.loads(rt.host.files[rt.learned_path].data)["sets"]["vpn_u1"]) == 4
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_the_read_limit_of_the_snapshot_covers_the_largest_snapshot_written():
    """Самый большой снимок, какой `stop` и такт вправе записать
    (`LEARNED_TOTAL` адресов вида 255.255.255.255), обязан читаться обратно —
    прежде запись шла без оглядки на предел чтения, и большой снимок при
    старте молча не возвращался."""
    from awgbot.core.os.host import READ_MAX
    sets = 64
    worst = {"at": time.time(), "sets": {f"vpn_u{i}": ["255.255.255.255"] * (route_ops.LEARNED_TOTAL // sets)
                                         for i in range(sets)}}
    size = len(json.dumps(worst, separators=(",", ":")).encode("ascii"))
    assert size <= route_ops.LEARNED_BYTES, (size, route_ops.LEARNED_BYTES)
    assert route_ops.LEARNED_BYTES > READ_MAX, "предел чтения снимка — прежний общий, а снимок бывает больше"


def test_a_snapshot_larger_than_the_common_read_limit_comes_back(rt):
    """Снимок больше общего предела чтения файла (1 МиБ — порядка 63 тыс.
    адресов) после перезагрузки возвращается целиком: прежде он молча не
    читался, и транзит оставался «холодным» как раз на больших наборах."""
    from awgbot.core.os.host import READ_MAX
    rt.api.dst_ensure("vpn_u2")
    # объём снимку даёт набор профиля, которого в образе уже нет (в ядро он не идёт — тест быстрый),
    # а возвращается набор, который есть
    big = {"vpn_u9": [f"10.9.{i // 256}.{i % 256}" for i in range(80000)], "vpn_u2": ["198.51.100.7"]}
    _snapshot(rt, big)
    assert len(rt.host.files[rt.learned_path].data) > READ_MAX, "снимок не больше прежнего предела — тест ни о чём"
    rt.kernel.reboot()
    rt.again().core.restore()
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"], "снимок больше общего предела чтения не вернулся"


def test_a_snapshot_over_its_read_limit_is_a_warning_not_a_silence(rt, monkeypatch, caplog):
    monkeypatch.setattr(route_ops, "LEARNED_BYTES", 64)
    rt.api.dst_ensure("vpn_u2")
    _snapshot(rt, {"vpn_u2": [f"198.51.100.{i}" for i in range(1, 30)]})
    rt.kernel.reboot()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        rt.again().core.restore()
    assert rt.kernel.table and rt.kernel.members("vpn_u2") == []
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "снимок" in warn[0].getMessage(), caplog.text


# ── правка над снесённой таблицей возвращает наученное ───────────────────────
def test_an_edit_over_a_deleted_table_puts_the_learned_back(rt):
    """Таблицу снесли, и до такта пришла правка (переключили транзит
    устройства): правка ставит таблицу заново, и наборы назначений встают с
    наученным со снимка. Прежде они вставали пустыми, а такт после этого
    расхождения не видел (строение то же) — наученное не возвращалось до
    перезагрузки."""
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.core.stop()
    rt.kernel.reboot()                                            # `nft delete table` руками
    assert rt.api.src_put("rt_src_u2", ("10.8.1.5", "10.8.1.6")) is True
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"], f"наученное не вернулось: {rt.kernel.sets}"
    assert rt.kernel.members("rt_src_u2") == ["10.8.1.5", "10.8.1.6"]


def test_an_edit_over_a_standing_table_does_not_reload_the_learned(rt):
    """Таблица стоит — правка наученное не трогает и снимок не перечитывает:
    одна операция на правку, как прежде."""
    _built(rt)
    rt.kernel.learn("vpn_u2", "198.51.100.7")
    rt.core.stop()
    n = rt.mark()
    rt.api.src_put("rt_src_u2", ("10.8.1.6",))
    assert [e.argv for e in rt.since(n) if e.argv == NFT_LOAD] == [NFT_LOAD], rt.since(n)
    assert rt.kernel.members("vpn_u2") == ["198.51.100.7"]


def test_a_tick_without_marking_reads_the_kernel_once(tmp_path):
    """Маркировку не включали (хуков в образе нет) — такт читает таблицу ядра
    один раз, для своей сверки; уборка прежней обвязки ядро не спрашивает:
    ей нечего ждать, а такт идёт каждую минуту на каждом хосте."""
    rt = _ready(_Rt(tmp_path))
    rt.core.check()                                              # первый такт: свои разовые дела
    n = rt.mark()
    rt.core.check()
    assert [e.argv for e in rt.since(n)] == [ROUTE_LIST], [e.argv for e in rt.since(n)]
