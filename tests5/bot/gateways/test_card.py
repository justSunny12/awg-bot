"""Карточка шлюза над подставным агентом: что сказал сервер и что — агент самого шлюза, роль и линия выпусков, пинг
значением-кнопкой, здоровье и питание, трафик месяца сторонами, блок сети; шлюз молчит или завис, шлюз сняли.

Цена ошибки: молчащий шлюз выглядит здоровым или держит экран десятки секунд; шлюзу чужой линии предлагают сделать его
активным; приём и передача шлюза перепутаны; двойное нажатие пинга гоняет службу хоста дважды; снятый шлюз —
«внутренняя ошибка» вместо списка.
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading
from typing import get_args

import pytest

from awgbot.agent.gw.model import Check
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import Hardware, Health, Module, Power
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Disk, Load, Resources
from awgbot.agent.routing.model import Active
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import (I1, NO_SLOT, Cfg, Channel, ChannelFault, Delivery, Fault, Lan, LanIssue, Link, Ping, Rekey, Smb, Space, Twin)
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage, Flow
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import FleetGw, Installed
from awgbot.bot import screens
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.handlers.admin.gateways import card, common
from awgbot.bot.keyboards.gateways import card as kb
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.middleware import ADMIN
from awgbot.proto.types import Addr4, Net4, Port
from awgbot.render import chat
from awgbot.render.gateways import card as words
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.units import GIB
from tests5.bot.gateways._stand import AT, ORION, VEGA, relayed, stand

NONE_SENT = Delivery(state="none", why=None, at=None)
LINKED = Link(slot=1, iface="awg-link-gw", port=Port(51821), cidr=Net4("10.250.0.0/30"), server_addr=Addr4("10.250.0.1"),
              gateway_addr=Addr4("10.250.0.2"), ok=True, handshake_at=AT, ext_ip=Addr4("203.0.113.10"), port_live=None,
              ping=Ping(ms=61, at=AT), ping_failed=False, rekey=Rekey(stage="", since=None, print="", auto="", busy=False),
              i1=I1(state="set", tries=0, next_at=None))
SPACE = Space(problem=None, table_error="", issues=[])
LAN = Lan(slot=1, nets=[], twins=[], addr=None, space=SPACE, resolver=None, peer_nets=[], lists=NONE_SENT,
          peer_ack=None)
SMB = Smb(slot=1, own=2, peer=1, delivery=NONE_SENT, tunnel=False)
BUILT = Cfg(slot=1, gen=4, gen_gateway=4, due=[], failed=[], applied_at=AT, retry=False, env_err=None, link_err=None, uplink_err=None)
HEARD = Channel(slot=1, online=True, link_fresh=True, since=AT, seen_at=AT, ever=True, has_snap=True, snapshot_at=AT, version="5.0.1",
                awg_generation=1, outdated=False, other=None, clock_skew=None, egress_ok=True, lan_addr=None, srv_ep=None, fault=None)
USED = DeviceUsage(device=11, limit=0, profile_limit=0, month=Flow(rx=3 * GIB, tx=GIB), period=Flow(rx=0, tx=0),
                   rf_month=Flow(rx=0, tx=0), last_handshake=None, online=True)
RES = Resources(cpu=Load(shown=12, centi=1200), ram=Load(shown=37, centi=3700), disk=Load(shown=5, centi=500),
                disk_avail=None, ram_total=8 * GIB, ram_available=5 * GIB,
                disks=[Disk(mount="/", total=200 * GIB, used=10 * GIB)],
                uptime=None, hostname="gw", at=AT, fresh=True)
HW = Hardware(hostname="gw", temp_mc=48500, power=Power(now=(), ever=()), smart="ok", kernels_total=1, kernels_missing=(),
              module=Module(version="", srcversion="", tag=""), at=AT, fresh=True)
AGENT = FleetGw(slot=1, version="5.0.1", online=True, active=True, release=True, participant=True, step=None)
FINE = Health(fresh=True, checks=(Check(code="guard", ok=True),), egress_ok=True, problems=0, at=AT)
SERVED = {"slots": (slots_api.Api, ("link", "lan", "smb", "ping", "cfg", "channel")), "traffic": (traffic_api.Api, ("of_gateways",)),
          "updates": (updates_api.Api, ("gateway", "installed")),
          "health": (health_api.Api, ("resources",)), "gw.mon": (mon_api.Api, ("state", "hardware"))}
ANSWERS = {"slots": {"link": LINKED, "lan": LAN, "smb": SMB, "ping": 43, "cfg": BUILT, "channel": HEARD}, "traffic": {"of_gateways": [USED]},
           "updates": {"gateway": AGENT, "installed": Installed(version="5.0.1", digest="", release_build=True, generation=1)},
           "health": {"resources": RES}, "gw.mon": {"state": FINE, "hardware": HW}}
GATEWAY_OPS = (("health", "resources"), ("gw.mon", "hardware"), ("gw.mon", "state"))
OFFLINE = ("unavailable", {"via": "gateway", "why": "offline"})
CARD1, CARD2, PING1 = GwSlotCB(action=gw.CARD, slot=1), GwSlotCB(action=gw.CARD, slot=2), GwSlotCB(action=kb.PING, slot=1)


def _stand(sockdir, **answers):
    """Стенд карточки; `answers` — модуль → {операция: ответ} поверх здешних."""
    said = {name: {**ANSWERS.get(name, {}), **answers.get(name, {})} for name in (*ANSWERS, *answers)}
    return stand(sockdir, served=SERVED, answers=said)


def _set(h, module: str, op: str, value=None, *, fn=None, refuse=None) -> None:
    """Сменить ответ операции по умолчанию."""
    got = h.modules[module].reset(op)
    if refuse is not None:
        got.refuse(op, *refuse)
    elif fn is not None:
        got.answer_with(op, fn)
    else:
        got.answer(op, value)


def _row(label: str, value: str) -> str:
    """Строка таблицы карточки, как её рисует `rich.facts`, без самой таблицы: строк в карточке много."""
    return rich.facts([(label, value)]).removeprefix("<table compact striped>").removesuffix("</table>")


@pytest.fixture
def listed(monkeypatch):
    """Список шлюзов — экран соседа; здесь — пробный, чтобы видеть, куда ушёл снятый шлюз."""
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))

    async def roster(_ref, **_):
        return rich.para("gateways-list"), None
    screens._BUILDERS[(gw.LIST_KIND, ADMIN)] = roster


async def test_the_card_tells_what_the_server_and_the_gateway_said(sockdir):
    async with _stand(sockdir) as h:
        await h.press(CARD1)
        shown = h.shown
    assert f"{words.CARRIES}" in shown and words.STANDBY not in shown and ORION.name in shown
    assert _row(words.PING, kb.ping(words.ping(61, False), 1)) in shown
    assert _row(words.LOAD, words.load(12, 48500, (3 * GIB, 8 * GIB))) in shown
    assert _row(terms.HEALTH, kb.health(words.HEALTH_OK, 1)) in shown
    assert words.address("203.0.113.10") in shown and words.smb((2, 1)) in shown and words.DISKS in shown
    assert words.POWER not in shown and words.MAKE_ACTIVE not in shown and words.REPAIR not in shown
    assert kb.refresh(1) in shown and words.foot(_clock(), None, kb.refresh(1)) not in shown
    assert sorted(relayed(h)) == sorted((f"{m}.{o}", 1) for m, o in GATEWAY_OPS)


def _clock():
    from datetime import datetime, timezone

    from awgbot.render.clock import Clock
    return Clock(tz=timezone.utc, now=datetime.now(timezone.utc))


async def test_a_standby_gateway_offers_to_carry_the_traffic(sockdir):
    async with _stand(sockdir) as h:
        await h.press(CARD2)
        shown = h.shown
    assert words.STANDBY in shown and words.CARRIES not in shown and terms.name(2, VEGA.name, VEGA.label) in shown
    assert gw.at(gw.SWITCH_ASK, 2).pack() in shown


async def test_a_gateway_of_another_line_is_told_and_offered_no_action(sockdir):
    other = dataclasses.replace(VEGA, usable=False)
    bad = dataclasses.replace(FINE, problems=2)
    async with _stand(sockdir, **{"gw.mon": {"state": bad}}) as h:
        h.modules["slots"].reset("get").answer_with("get", lambda slot: other if int(slot) == 2 else ORION)
        await h.press(CARD2)
        shown = h.shown
    assert chat.GATEWAY_LINE in shown and words.HEALTH_BAD in shown
    for absent in (words.STANDBY, words.CARRIES, gw.at(gw.SWITCH_ASK, 2).pack(), gw.at(gw.REPAIR, 2, gw.CARD).pack()):
        assert absent not in shown


@pytest.mark.parametrize("where, code", [("env_err", "admin"), ("env_err", "wide_net"), ("link_err", "conf"), ("uplink_err", "conf"),
                                         ("link_err", "host")])
async def test_settings_the_server_could_not_build_are_told_on_the_card(sockdir, where, code):
    """Правки сервера до шлюза не дойдут: без этой строки администратор узнал бы об этом только из журнала."""
    async with _stand(sockdir, slots={"cfg": dataclasses.replace(BUILT, **{where: code})}) as h:
        await h.press(CARD1)
        shown = h.shown
    assert words.unbuilt(code) in shown and words.CARRIES in shown


async def test_built_settings_are_not_mentioned(sockdir):
    async with _stand(sockdir) as h:
        await h.press(CARD1)
        shown = h.shown
    assert not any(words.unbuilt(code) in shown for code in ("env", "admin", "wide_net", "host", "conf"))


async def test_the_card_opens_when_the_settings_are_not_read(sockdir):
    async with _stand(sockdir) as h:
        _set(h, "slots", "cfg", refuse=("timeout", {}))
        await h.press(CARD1)
        shown = h.shown
    assert words.CARRIES in shown and words.HEALTH_OK in shown
    assert not any(words.unbuilt(code) in shown for code in ("admin", "wide_net", "host", "conf"))


async def test_a_gateway_of_another_line_is_not_told_about_settings(sockdir):
    """Чужой линии выпусков документ не едет вовсе: сказано одно — обновить."""
    async with _stand(sockdir, slots={"cfg": dataclasses.replace(BUILT, link_err="conf")}) as h:
        h.modules["slots"].reset("get").answer_with("get", lambda slot: dataclasses.replace(ORION, usable=False))
        await h.press(CARD1)
        shown = h.shown
    assert chat.GATEWAY_LINE in shown and words.unbuilt("conf") not in shown


@pytest.mark.parametrize("version, usable, said", [
    ("5.0.0", True, True), ("5.0.1", True, False), ("5.0.2", True, False), ("", True, False), ("4.9.0", False, False)],
    ids=["behind", "same", "newer", "unknown", "other-line"])
async def test_a_gateway_behind_the_server_is_told_with_both_versions(sockdir, version, usable, said):
    """Сервер отставший шлюз сам не обновляет: молчащая карточка оставила бы его на прежней версии незамеченным."""
    served = {"updates": {"gateway": dataclasses.replace(AGENT, version=version)}}
    async with _stand(sockdir, **served) as h:
        if not usable:
            h.modules["slots"].reset("get").answer_with("get", lambda slot: dataclasses.replace(ORION, usable=False))
        await h.press(CARD1)
        assert (words.behind(version, "5.0.1") in h.shown) is said
        assert h.shown.count("5.0.1") == int(said), "версия сервера названа не той строкой"


@pytest.mark.parametrize("skew", [180, -7200])
async def test_a_gateway_whose_clock_went_off_is_told_which_way(sockdir, skew):
    """Канал часов не сверяет: кроме карточки, об ушедших часах не скажет никто, а по ним идут TLS и расписания."""
    async with _stand(sockdir, slots={"channel": dataclasses.replace(HEARD, clock_skew=skew)}) as h:
        await h.press(CARD1)
        assert words.clock_off(skew) in h.shown and words.clock_off(-skew) not in h.shown


@pytest.mark.parametrize("online, code, told", [(False, "hello_timeout", True), (True, "hello_timeout", False),
                                                (False, "io", False)], ids=["offline", "online", "no-words"])
async def test_why_the_link_was_cut_is_told_only_while_the_gateway_is_away(sockdir, online, code, told):
    away = dataclasses.replace(HEARD, online=online, fault=Fault(code=code, at=AT))
    async with _stand(sockdir, slots={"channel": away}) as h:
        await h.press(CARD1)
        said = words.fault("hello_timeout", _clock().tg_r(AT))
        assert (said in h.shown) is told


def test_every_fault_the_server_writes_has_words():
    """`io` и `displaced` сервер не пишет: обрыв соединения и вторая сессия — не отказ."""
    codes = set(get_args(ChannelFault)) - {"io", "displaced"}
    assert codes and [c for c in sorted(codes) if not words.fault(c, "x")] == []


async def test_a_channel_not_read_keeps_the_card_and_the_word_about_settings(sockdir):
    built = dataclasses.replace(BUILT, env_err="wide_net")
    async with _stand(sockdir, slots={"cfg": built}) as h:
        _set(h, "slots", "channel", refuse=("failed", {"why": "io"}))
        await h.press(CARD1)
        assert words.unbuilt("wide_net") in h.shown


async def test_a_gateway_missing_from_the_fleet_keeps_the_card(sockdir):
    async with _stand(sockdir, updates={"gateway": None}) as h:
        await h.press(CARD1)
        assert _row(words.PING, kb.ping(words.ping(61, False), 1)) in h.shown


async def test_no_link_to_the_gateway_says_so_and_keeps_what_the_server_knows(sockdir):
    async with _stand(sockdir) as h:
        for module, op in GATEWAY_OPS:
            _set(h, module, op, refuse=OFFLINE)
        await h.press(CARD1)
        shown = h.shown
    assert _row(words.LOAD, terms.NO_LINK) in shown and _row(terms.HEALTH, kb.health(terms.NO_LINK, 1)) in shown
    assert words.DISKS not in shown and words.POWER not in shown and words.HEALTH_OK not in shown
    assert words.foot(_clock(), None, kb.refresh(1)) in shown
    assert words.address("203.0.113.10") in shown and words.CARRIES in shown and h.answers == [("", False)]


async def test_a_silent_host_service_of_the_gateway_is_not_a_measurement(sockdir):
    host = ("unavailable", {"via": "core", "code": "failed"})
    async with _stand(sockdir) as h:
        _set(h, "health", "resources", refuse=host)
        _set(h, "gw.mon", "state", refuse=host)
        await h.press(CARD1)
        shown = h.shown
    assert _row(words.LOAD, words.load(None, 48500, None)) in shown and words.HEALTH_OK not in shown
    assert _row(terms.HEALTH, kb.health(words.HEALTH_ASK, 1)) in shown


async def test_a_hung_gateway_does_not_hold_the_card(sockdir, monkeypatch):
    monkeypatch.setattr(common, "SLOW_READ", 0.3)
    hold = threading.Event()

    def hung(value):
        def fn(**_):
            hold.wait(10)
            return value
        return fn
    async with _stand(sockdir) as h:
        try:
            for (module, op), value in zip(GATEWAY_OPS, (RES, HW, FINE)):
                _set(h, module, op, fn=hung(value))
            await h.press(CARD1)
            shown = h.shown
        finally:
            hold.set()
    assert _row(words.LOAD, terms.NO_LINK) in shown and words.address("203.0.113.10") in shown


async def test_the_gateway_is_asked_at_once_and_not_one_reading_after_another(sockdir):
    """Пачка шлюза и его проверки отвечают, только когда спрошены обе: поочерёдный опрос ждал бы предела и показал бы
    «нет связи»."""
    both = threading.Barrier(2, timeout=8)

    def met(value):
        def fn(**_):
            both.wait()
            return value
        return fn
    async with _stand(sockdir) as h:
        _set(h, "health", "resources", fn=met(RES))
        _set(h, "gw.mon", "state", fn=met(FINE))
        await h.press(CARD1)
        shown = h.shown
    assert _row(words.LOAD, words.load(12, 48500, (3 * GIB, 8 * GIB))) in shown and words.HEALTH_OK in shown


@pytest.mark.parametrize("health, hw, said, repair", [
    (dataclasses.replace(FINE, checks=()), HW, words.HEALTH_ASK, False),
    (dataclasses.replace(FINE, problems=3), HW, words.HEALTH_BAD, True),
    (FINE, dataclasses.replace(HW, smart="fail"), words.HEALTH_SMART, True),
], ids=["no-checks-yet", "problems", "smart"])
async def test_health_is_green_only_on_checks_without_problems(sockdir, health, hw, said, repair):
    async with _stand(sockdir, **{"gw.mon": {"state": health, "hardware": hw}}) as h:
        await h.press(CARD1)
        shown = h.shown
    assert _row(terms.HEALTH, kb.health(said, 1)) in shown and words.HEALTH_OK not in shown
    assert (gw.at(gw.REPAIR, 1, gw.CARD).pack() in shown) is repair


async def test_power_is_told_only_when_a_bit_is_up(sockdir):
    low = dataclasses.replace(HW, power=Power(now=("under_voltage", "throttled"), ever=("under_voltage",)))
    async with _stand(sockdir, **{"gw.mon": {"hardware": low}}) as h:
        await h.press(CARD1)
        shown = h.shown
    assert _row(words.POWER, words.power(["under_voltage", "throttled"])) in shown


async def test_the_month_parts_are_what_the_gateway_sent_up_and_got_down(sockdir):
    async with _stand(sockdir) as h:
        await h.press(SetCB(sec="svc", act="do", key="arrows", val="on"))
        await h.press(CARD1)
        shown = h.shown
    assert words.traffic(4 * GIB, (3 * GIB, GIB)) in shown and words.traffic(4 * GIB, (GIB, 3 * GIB)) not in shown


async def test_a_gateway_without_traffic_records_has_no_data_not_zero(sockdir):
    async with _stand(sockdir, traffic={"of_gateways": []}) as h:
        await h.press(CARD1)
        assert words.traffic(None, None) in h.shown


async def test_the_network_block_shows_six_addresses_and_doors_to_the_list(sockdir):
    twins = [Twin(real=Net4(f"192.0.2.{n * 16}/28"), twin=Net4(f"198.51.100.{n * 16}/28")) for n in range(7)]
    issue = LanIssue(kind="reserved", net=Net4("203.0.113.0/24"), twin=None, other=None, other_twin=None, blocks_link=False)
    lan = dataclasses.replace(LAN, twins=twins, space=dataclasses.replace(SPACE, issues=[issue]))
    async with _stand(sockdir, slots={"lan": lan}) as h:
        await h.press(CARD1)
        shown = h.shown
    assert shown.count(" → ") == words.TWINS_SHOWN and "192.0.2.96/28" not in shown
    assert kb.nets(words.ALL, 1) in shown and kb.nets(words.UNSEEN, 1) in shown


async def test_names_from_people_are_escaped(sockdir):
    odd = dataclasses.replace(ORION, name="A<b>&B")
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("get").answer("get", odd)
        await h.press(CARD1)
        shown = h.shown
    assert "A&lt;b&gt;&amp;B" in shown and "A<b>" not in shown


async def test_a_ping_measures_now_and_the_card_shows_it_in_place(sockdir):
    async with _stand(sockdir) as h:
        await h.press(CARD1)
        await h.press(PING1)
        shown = h.shown
        calls = h.modules["slots"].calls_of("ping")
    assert [int(c["slot"]) for c in calls] == [1]
    assert _row(words.PING, kb.ping(words.ping(43, False), 1)) in shown and h.answers[-1] == ("", False)


async def test_a_ping_without_an_answer_is_an_outcome_not_a_refusal(sockdir):
    async with _stand(sockdir, slots={"ping": None}) as h:
        await h.press(PING1)
        shown = h.shown
    assert _row(words.PING, kb.ping(words.PING_SILENT, 1)) in shown and h.answers[-1] == ("", False)


async def test_a_ping_the_host_service_did_not_do_is_said(sockdir):
    async with _stand(sockdir) as h:
        _set(h, "slots", "ping", refuse=("unavailable", {"via": "core", "code": "failed"}))
        await h.press(PING1)
    assert h.answers[-1][1] is True and chat.HOST_SILENT[:20] in h.answers[-1][0]


async def test_a_second_ping_while_the_first_measures_does_not_measure(sockdir):
    began, go = threading.Event(), threading.Event()

    def slow(slot):
        began.set()
        go.wait(10)
        return 50
    async with _stand(sockdir) as h:
        _set(h, "slots", "ping", fn=slow)
        try:
            first = asyncio.ensure_future(h.press(PING1))
            await asyncio.to_thread(began.wait, 5)
            await h.press(PING1)
        finally:
            go.set()
        await first
        calls = h.modules["slots"].calls_of("ping")
    assert len(calls) == 1


@pytest.mark.parametrize("pressed", [CARD1, PING1], ids=["card", "ping"])
async def test_a_removed_gateway_opens_the_list(sockdir, listed, pressed):
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        _set(h, "slots", "ping", refuse=("failed", {"why": NO_SLOT}))
        await h.press(pressed)
        assert "gateways-list" in h.shown and h.answers[-1] == (Toast.no_slot, True)


async def test_a_link_from_a_message_opens_the_card(sockdir):
    async with _stand(sockdir, routing={"active": Active(slot=2, switched_at=None, hold=None)}) as h:
        await h.say(f"/start gw-{ORION.id}")
        shown = h.shown
    assert words.STANDBY in shown and ORION.name in shown


async def test_a_reading_past_its_limit_is_an_agent_timeout_and_unknown_to_the_card():
    from awgbot.bot import errors, reads

    got = await reads.tried(asyncio.Event().wait(), 0.01)
    assert errors.kind_of(got) == "timeout" and common.far(got) is None


@pytest.mark.parametrize("stage, shown", [("staged", True), ("going", False), ("switched", False), ("", False)])
async def test_new_keys_that_wait_for_the_gateway_are_a_line_with_the_recall(sockdir, stage, shown):
    """Ждущая смена держит копии и обновление: она видна на карточке и отзывается отсюда. Переход уже идёт — нет."""
    rekey = Rekey(stage=stage, since=AT if stage else None, print="", auto="", busy=bool(stage))
    async with _stand(sockdir, slots={"link": dataclasses.replace(LINKED, rekey=rekey)}) as h:
        await h.press(CARD1)
        assert (words.KEYS in h.shown) is shown
        assert (SetCB(sec=gw.KEYS, act="do", key=gw.RECALL, val="1").pack() in h.shown) is shown


async def test_the_card_costs_four_lines_and_only_long_readings_go_alone(sockdir):
    """Мгновенное — двумя пачками, серверу и шлюзу; отдельно — то, за чем ходят к службе хоста: в пачке оно держало бы
    весь экран."""
    async with _stand(sockdir) as h:
        got = await h.s.agent.lines_of(lambda: h.press(CARD1))
    assert got == sorted([("slots.get", "routing.active", "slots.link", "slots.lan", "slots.smb", "traffic.of_gateways",
                           "updates.gateway", "updates.installed"),
                          ("health.resources", "gw.mon.hardware"), ("gw.mon.state",), ("slots.cfg", "slots.channel")])
