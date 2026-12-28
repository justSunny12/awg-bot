"""Включить или выключить VPN за шлюзом, «🛜 Настройка роутера» и «🔀 Адреса в туннеле» над подставным агентом.

Вопрос: несёт положение, которого хотят, и открывается только когда режим другой; связь подсетей и свой резолвер — по
прочитанному; «да» уходит один раз, говорит, применит ли шлюз сам, и ведёт к командам роутеру или к экрану VPN за
шлюзом; отказы — словами, обрыв — «исход неизвестен». Команды: подсеть сервера, адрес шлюза или заглушка с причиной,
вкладка не спрашивает шлюз второй раз. Адреса в туннеле — страницами, без связи — «нет связи».

Цена ошибки: VPN за шлюзом включается не в ту сторону или дважды; администратор считает, что шлюз уже применил режим,
а агент устарел; в командах роутеру чужой или пустой адрес без предупреждения — локальная сеть без интернета;
оборванная связь выдаётся за отказ.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace

import pytest

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.lan.model import Router, Seat
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import (LAN_REFUSED, NO_SLOT, Cfg, CfgFailed, Channel, Delivery, GwReason, Lan, LanRefused,
                                      LanSorted, Peer, Peers, Space)
from awgbot.bot import screens
from awgbot.bot.callbacks import CancelCB, GwSlotCB, PageCB, SetCB
from awgbot.bot.handlers.admin.gateways import transit
from awgbot.bot.keyboards.gateways import router as rkeys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import transit as tkeys
from awgbot.bot.keyboards.gateways import tunnel as ukeys
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.middleware import ADMIN
from awgbot.render import chat
from awgbot.render.gateways import router as rw
from awgbot.render.gateways import setup as sw
from awgbot.render.gateways import terms as words
from awgbot.render.gateways import transit as tw
from awgbot.render.gateways import tunnel as uw
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, is_long, toast_cap
from tests5.bot._agent import until
from tests5.bot.gateways._stand import ORION, VEGA, relayed, stand
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import PUBLIC

NET = "192.0.2.0/24"
OFF = replace(ORION, lan_subnets=[NET])
ON = replace(OFF, lan_mode=True)
LAN = Lan(slot=1, nets=[NET], twins=[], addr=None, space=Space(problem=None, table_error="", issues=[]), resolver=None,
          peer_nets=[], lists=Delivery(state="none", why=None, at=None), peer_ack=None)
LIVE = Channel(slot=1, online=True, link_fresh=True, since=None, seen_at=None, ever=True, has_snap=True, snapshot_at=None,
               version="5.0.0", awg_generation=None, outdated=False, other=None, clock_skew=None, egress_ok=None,
               lan_addr=None, srv_ep=None, fault=None)
ALONE = Peers(off="transit", peers=[])
SERVER = Server(role="active", standby=False, slot_name="Орион", version=None, lan_virtual=("10.240.1.0/24",))
SERVED = {
    "slots": (slots_api.Api, ("peers", "channel", "lan", "lan_check", "lan_mode", "cfg")),
    "gw.lan": (lan_api.Api, ("router",)),
    "gw.channel": (channel_api.Api, ("server",)),
}
AWAY = ("unavailable", {"via": "gateway", "why": "offline"})
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
STALE = (chat.STALE_MENU, False)
ASK_ON, ASK_OFF = kb.at(kb.TRANSIT_ASK, 1, kb.ON), kb.at(kb.TRANSIT_ASK, 1, kb.OFF)
YES_ON, YES_OFF = kb.at(tkeys.YES, 1, kb.ON), kb.at(tkeys.YES, 1, kb.OFF)
ROUTER = kb.at(kb.ROUTER, 1)


def _stand(sockdir, slot=OFF, *, others=(VEGA,), peers=ALONE, channel=LIVE, router=Router(net=NET, addr="192.0.2.20", seats=(Seat("192.0.2.0/24", "192.0.2.20"),)),
           lan=LAN):
    return stand(sockdir, served=SERVED, answers={
        "slots": {"list": [slot, *others], "peers": peers, "channel": channel, "lan": lan, "lan_mode": None},
        "gw.lan": {"router": router}, "gw.channel": {"server": SERVER}})


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _buttons(h) -> list[str]:
    """Кнопки под последним показанным сообщением."""
    last = next(m for m in reversed(h.s.tg.sent) if m.__api_method__ in ("editMessageText", "sendMessage"))
    return [b.callback_data for row in last.reply_markup.inline_keyboard for b in row]


def _modes(h) -> list[tuple[int, bool]]:
    return [(int(c["slot"]), bool(c["on"])) for c in h.modules["slots"].calls_of("lan_mode")]


@pytest.fixture(autouse=True)
def hosts(monkeypatch):
    """Экран VPN за шлюзом и список шлюзов пишут другие экраны: здесь — пробные, чтобы было куда вернуться."""
    def probe(label):
        async def build(_ref, **_):
            return rich.para(label), None
        return build
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))
    monkeypatch.setitem(screens._BUILDERS, (kb.LIST_KIND, ADMIN), probe("probe-list"))
    monkeypatch.setitem(screens._BUILDERS, (kb.VPN_KIND, ADMIN), probe("probe-vpn"))


# ── вопрос ───────────────────────────────────────────────────────────────────
async def test_the_question_carries_the_wanted_position_and_goes_back_to_vpn(sockdir):
    async with _stand(sockdir) as h:
        await h.press(ASK_ON)
        datas = _datas(h)
        assert "probe-vpn" in h.shown and tw.ask(words.name(1, ORION.name), True)[0] in h.shown
        assert YES_ON.pack() in datas and YES_OFF.pack() not in datas
        assert CancelCB(kind=kb.VPN_KIND, ref=1).pack() in datas and _modes(h) == []
    async with _stand(sockdir, ON, peers=Peers(off="", peers=[Peer(slot=2, twins=[])])) as h:
        await h.press(ASK_OFF)
        assert YES_OFF.pack() in _datas(h) and tw.linked_off(words.name(1, ORION.name)) in h.shown
        assert tkeys.resolver() not in h.shown, "свой резолвер — только при включении"


async def test_an_old_button_without_the_position_is_stale(sockdir):
    async with _stand(sockdir) as h:
        await h.press(kb.at(kb.TRANSIT_ASK, 1))
        await h.press(kb.at(tkeys.YES, 1))
        assert h.answers == [STALE, STALE] and _modes(h) == []


@pytest.mark.parametrize("slot, ask, said", [(ON, ASK_ON, tw.ALREADY_ON), (OFF, ASK_OFF, tw.ALREADY_OFF)], ids=["on", "off"])
async def test_the_position_already_there_opens_no_question(sockdir, slot, ask, said):
    async with _stand(sockdir, slot) as h:
        await h.press(ask)
        assert h.answers == [(said, False)] and "probe-vpn" in h.shown
        assert not any(f":{tkeys.YES}:" in d for d in _datas(h))


# ── подсеть, с которой включают ──────────────────────────────────────────────
OTHER = kb.at(kb.IN_LAN, 1)
MINE = "198.51.100.0/24"


def _checks(h, **why: str) -> None:
    """Сервер берёт всё, кроме названного: `why` — причина по подсети (точки и дробь — подчёркиваниями)."""
    bad = {k.lstrip("n").replace("_", ".").replace("..", "/"): v for k, v in why.items()}

    def check(slot, text):
        nets = text.split()
        return LanSorted(kept=[n for n in nets if n not in bad],
                         refused=[LanRefused(entry=n, why=bad[n]) for n in nets if n in bad])
    h.modules["slots"].reset("lan_check").answer_with("lan_check", check)


def _put(h) -> list[tuple[bool, str | None]]:
    return [(bool(c["on"]), c.get("net")) for c in h.modules["slots"].calls_of("lan_mode")]


def _bare(sockdir, *stands: str, **kw):
    seats = tuple(Seat(net, net.replace(".0/24", ".20")) for net in stands)
    return _stand(sockdir, ORION, router=Router(net=None, addr=None, seats=seats), **kw)


async def test_a_gateway_without_subnets_is_asked_where_it_stands_and_yes_writes_it(sockdir):
    """Подсеть называет шлюз; до «да» ничего не записано, «да» везёт её вместе с режимом."""
    async with _bare(sockdir, NET) as h:
        _checks(h)
        await h.press(ASK_ON)
        assert tw.local(NET, tkeys.other(1), True) in h.shown and YES_ON.pack() in _datas(h) and OTHER.pack() in _datas(h)
        assert _put(h) == [], "до «да» ничего не записано"
        await h.press(YES_ON)
        assert _put(h) == [(True, NET)]


async def test_several_subnets_name_the_first_and_offer_no_other(sockdir):
    async with _stand(sockdir, replace(ORION, lan_subnets=[NET, MINE])) as h:
        await h.press(ASK_ON)
        assert tw.local(NET, "", False) in h.shown and OTHER.pack() not in _datas(h)
    async with _stand(sockdir, replace(ORION, lan_subnets=[MINE, NET])) as h:
        await h.press(ASK_ON)
        assert h.answers[-1] == (toast_cap(f"{tw.not_here(MINE, [NET])}. {tw.FIX_NETS}"), True), "шлюз режима не применит"


async def test_the_only_subnet_where_the_gateway_is_not_gives_way_to_its_own(sockdir):
    """Подсеть записали не ту — вопрос предлагает настоящую; молчит шлюз — остаётся записанная."""
    async with _stand(sockdir, replace(ORION, lan_subnets=[MINE])) as h:
        _checks(h)
        await h.press(ASK_ON)
        assert tw.local(NET, tkeys.other(1), True) in h.shown
        await h.press(YES_ON)
        assert _put(h) == [(True, NET)]
    async with _stand(sockdir, replace(ORION, lan_subnets=[MINE])) as h:
        h.modules["gw.lan"].reset("router").refuse("router", *AWAY)
        await h.press(ASK_ON)
        assert tw.local(MINE, tkeys.other(1), False) in h.shown


async def test_a_typed_subnet_where_the_gateway_is_not_is_refused_with_where_it_is(sockdir):
    async with _bare(sockdir, NET) as h:
        _checks(h)
        await h.press(OTHER)
        await h.say(MINE)
        assert tw.not_here(MINE, [NET]) in h.shown and YES_ON.pack() not in _datas(h) and await h.waiting()


async def test_the_first_subnet_the_server_takes_is_offered(sockdir):
    async with _bare(sockdir, MINE, NET) as h:
        _checks(h, n198_51_100_0__24="users")
        await h.press(ASK_ON)
        assert tw.local(NET, tkeys.other(1), True) in h.shown and MINE not in h.shown


async def test_nothing_is_promised_to_open_when_tunnel_addresses_are_off(sockdir):
    async with _bare(sockdir, NET, peers=Peers(off="off", peers=[])) as h:
        _checks(h)
        await h.press(ASK_ON)
        assert tw.local(NET, tkeys.other(1), False) in h.shown


@pytest.mark.parametrize("how", ["silent", "nothing", "unfit"])
async def test_an_unknown_subnet_is_asked_for_at_once(sockdir, how):
    async with _bare(sockdir, *(() if how == "nothing" else (NET,))) as h:
        _checks(h, n192_0_2_0__24="link")
        if how == "silent":
            h.modules["gw.lan"].reset("router").refuse("router", *AWAY)
        await h.press(ASK_ON)
        assert all(one in h.shown for one in tw.net_ask(words.name(1, ORION.name), True)) and "probe-vpn" in h.shown
        assert YES_ON.pack() not in _datas(h) and not any(alert for _, alert in h.answers)
        _checks(h)
        h.modules["gw.lan"].reset("router").refuse("router", *AWAY)      # где он, не узнать — верим человеку
        await h.say(MINE)
        assert tw.local(MINE, tkeys.other(1), True) in h.shown
        await h.press(YES_ON)
        assert _put(h) == [(True, MINE)]


async def test_another_subnet_is_typed_over_the_question_and_comes_back_to_it(sockdir):
    async with _bare(sockdir, NET, MINE) as h:
        _checks(h)
        await h.press(ASK_ON)
        await h.press(OTHER)
        assert all(one in h.shown for one in tw.net_ask(words.name(1, ORION.name), False)) and "probe-vpn" in h.shown
        await h.say("198.51.100.7/24")
        assert tw.local(MINE, tkeys.other(1), True) in h.shown, "адрес с маской — подсеть"
        assert _put(h) == []
        await h.press(YES_ON)
        assert _put(h) == [(True, MINE)]


@pytest.mark.parametrize("typed, said", [("192.0.2.0/24 198.51.100.0/24", tw.NET_ONE), ("192.0.2.0/24,198.51.100.0/24", tw.NET_ONE),
                                         (MINE, sw.why("users"))])
async def test_an_unfit_subnet_says_why_and_the_input_stays(sockdir, typed, said):
    async with _bare(sockdir, NET) as h:
        _checks(h, n198_51_100_0__24="users")
        await h.press(OTHER)
        await h.say(typed)
        assert said in h.shown and YES_ON.pack() not in _datas(h)
        await h.say(NET)
        assert tw.local(NET, tkeys.other(1), True) in h.shown and _put(h) == []


async def test_what_changed_while_typing_decides(sockdir):
    """Пока вводили: шлюзу задали несколько подсетей — вопрос о первой; режим включили — экран, а не вопрос; шлюз сняли — список."""
    async with _bare(sockdir, NET, MINE) as h:
        _checks(h)
        await h.press(OTHER)
        h.modules["slots"].reset("get").answer_with("get", lambda slot: replace(OFF, lan_subnets=[NET, MINE]))
        await h.say(MINE)
        assert tw.local(NET, "", False) in h.shown
        await h.press(OTHER)
        h.modules["slots"].reset("get").answer_with("get", lambda slot: ON)
        await h.say(MINE)
        assert "probe-vpn" in h.shown and YES_ON.pack() not in _datas(h)
        await h.press(OTHER)
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.say(MINE)
        assert "probe-list" in h.shown and _put(h) == []


async def test_a_gateway_that_answers_after_the_admin_left_opens_nothing(sockdir):
    entered, release = threading.Event(), threading.Event()

    def slow(**_):
        entered.set()
        assert release.wait(10)
        return Router(net=None, addr=None, seats=(Seat(NET, "192.0.2.20"),))
    async with _bare(sockdir, NET) as h:
        _checks(h)
        h.modules["gw.lan"].reset("router").answer_with("router", slow)
        first = asyncio.create_task(h.press(ASK_ON))
        await until(entered.is_set)
        await h.press(kb.at(kb.NETS, 1))
        shown = h.shown
        release.set()
        await first
        assert h.shown == shown and YES_ON.pack() not in _datas(h)


async def test_the_link_names_the_other_gateways_that_carry_vpn(sockdir):
    third = replace(VEGA, id=3, name="Лира", label="", lan_mode=True)
    others = (replace(VEGA, lan_mode=True), third, replace(VEGA, id=4, name="Сириус", lan_mode=True, usable=False))
    async with _stand(sockdir, others=others) as h:
        await h.press(ASK_ON)
        assert tw.linked_on([words.name(2, VEGA.name, VEGA.label), "Лира"]) in h.shown and "Сириус" not in h.shown
    async with _stand(sockdir, others=others, peers=Peers(off="off", peers=[])) as h:
        await h.press(ASK_ON)
        assert "🔗" not in h.shown, "адреса в туннеле выключены — связи не будет"
    async with _stand(sockdir) as h:
        await h.press(ASK_ON)
        assert "🔗" not in h.shown, "других шлюзов с VPN за шлюзом нет"


async def test_the_resolver_line_is_only_when_it_is_known_to_be_missing(sockdir):
    async with _stand(sockdir) as h:
        await h.press(ASK_ON)
        assert tw.no_resolver(tkeys.resolver()) in h.shown
        assert SetCB(sec=sections.RESOLVER).pack() in _datas(h)
        for mode in ("private", None):
            r = h.modules["resolver"].reset("users")
            if mode is None:
                r.refuse("users", *HOST_DOWN)
            else:
                r.answer("users", replace(PUBLIC, mode=mode))
            await h.press(ASK_ON)
            assert YES_ON.pack() in _datas(h) and tkeys.resolver() not in h.shown, mode


async def test_names_from_people_are_escaped(sockdir):
    odd = replace(OFF, name="<b>Орион</b>", label="a&b")
    async with _stand(sockdir, odd, others=(replace(VEGA, name="<i>", lan_mode=True),)) as h:
        await h.press(ASK_ON)
        assert "<b>Орион</b>" not in h.shown and "&lt;b&gt;Орион&lt;/b&gt; (a&amp;b)" in h.shown
        assert "(&lt;i&gt; (дача))" in h.shown


async def test_a_removed_gateway_opens_the_list_and_another_line_is_refused(sockdir):
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(ASK_ON)
        assert h.answers == [(Toast.no_slot, True)] and "probe-list" in h.shown
    async with _stand(sockdir, replace(OFF, usable=False)) as h:
        await h.press(ASK_ON)
        assert h.answers == [(toast_cap(chat.GATEWAY_LINE), True)] and _modes(h) == []


# ── «да» ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("channel, how", [(LIVE, ""), (replace(LIVE, outdated=True), "outdated"),
                                          (replace(LIVE, online=False), "offline"),
                                          (replace(LIVE, online=False, outdated=True), "outdated")],
                         ids=["applies", "outdated", "offline", "offline-outdated"])
async def test_turning_on_says_how_the_gateway_learns_and_opens_the_commands(sockdir, channel, how):
    async with _stand(sockdir, channel=channel) as h:
        await h.press(ASK_ON)
        await h.press(YES_ON)
        said = tw.done(True, how)
        assert _modes(h) == [(1, True)] and h.answers[-1] == (said, is_long(said))
        assert rw.mikrotik(NET, "192.0.2.20") in h.shown and kb.at(kb.ROUTER_ON, 1, "ow.192.0.2.20").pack() in _buttons(h)


async def test_turning_off_goes_back_to_vpn(sockdir):
    async with _stand(sockdir, ON) as h:
        await h.press(ASK_OFF)
        await h.press(YES_OFF)
        assert _modes(h) == [(1, False)] and h.answers[-1] == (tw.done(False, ""), False) and "probe-vpn" in h.shown


async def test_a_double_yes_switches_once(sockdir):
    entered, release = threading.Event(), threading.Event()

    def slow(**_):
        entered.set()
        assert release.wait(10)
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("lan_mode").answer_with("lan_mode", slow)
        await h.press(ASK_ON)
        first = asyncio.create_task(h.press(YES_ON))
        await until(entered.is_set)
        await h.press(YES_ON)
        release.set()
        await first
        assert len(h.modules["slots"].calls_of("lan_mode")) == 1
        assert [a for a in h.answers if a == (tw.done(True, ""), False)] == [(tw.done(True, ""), False)]


async def test_a_yes_without_its_question_is_stale(sockdir):
    async with _stand(sockdir) as h:
        await h.press(YES_ON)
        assert h.answers == [STALE] and _modes(h) == []


async def test_the_mode_changed_meanwhile_is_said_and_not_sent(sockdir):
    async with _stand(sockdir) as h:
        await h.press(ASK_ON)
        h.modules["slots"].reset("get").answer_with("get", lambda slot: ON)   # включил другой администратор
        await h.press(YES_ON)
        assert _modes(h) == [] and h.answers[-1] == (tw.ALREADY_ON, False) and "probe-vpn" in h.shown


@pytest.mark.parametrize("why", sorted(transit.REFUSED))
async def test_a_refusal_is_said_in_words_and_the_question_stays(sockdir, why):
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("lan_mode").refuse("lan_mode", "failed", {"why": why})
        await h.press(ASK_ON)
        await h.press(YES_ON)
        assert h.answers[-1] == (toast_cap(transit.REFUSED[why]), True)
        h.modules["slots"].reset("lan_mode").answer("lan_mode", None)
        await h.press(YES_ON)
        assert len(h.modules["slots"].calls_of("lan_mode")) == 2 and h.answers[-1] == (tw.done(True, ""), False)


async def test_a_link_lost_mid_switch_is_unknown_not_refused(sockdir):
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("lan_mode").refuse("lan_mode", "timeout", {})
        await h.press(ASK_ON)
        await h.press(YES_ON)
        assert h.answers[-1] == (toast_cap(chat.TIMED_OUT), True) and "probe-vpn" in h.shown
        assert chat.INTERNAL not in "".join(a for a, _ in h.answers)


async def test_a_gateway_removed_before_yes_opens_the_list(sockdir):
    async with _stand(sockdir) as h:
        await h.press(ASK_ON)
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(YES_ON)
        assert h.answers[-1] == (Toast.no_slot, True) and "probe-list" in h.shown and _modes(h) == []


# ── команды роутеру ──────────────────────────────────────────────────────────
ADDR = "192.0.2.20"
UNDO = "lan_undo"


def _is(h, recipe: str) -> bool:
    return recipe in h.shown


async def test_the_commands_are_one_message_with_two_tabs_and_ready(sockdir):
    """Команды встают на место экрана: ни экрана над ними, ни второго сообщения."""
    async with _stand(sockdir, ON, router=Router(net="198.51.100.0/24", addr=ADDR)) as h:
        await h.press(ROUTER)
        assert len(_card.bodies(h.s)) == 1 and _is(h, rw.mikrotik(NET, ADDR)) and "198.51.100.0/24" not in h.shown
        assert h.shown.startswith(f"<b>{rw.TITLE}</b>") and rw.PLACEHOLDER not in h.shown and rw.FIRST_ONLY not in h.shown
        assert _buttons(h) == [kb.at(kb.ROUTER, 1, f"mt.{ADDR}").pack(), kb.at(kb.ROUTER, 1, f"ow.{ADDR}").pack(), kb.at(kb.VPN, 1).pack()]
        assert relayed(h) == [("gw.lan.router", 1)]
        await h.press(_buttons(h)[1])
        assert _is(h, rw.openwrt(NET, ADDR)) and relayed(h) == [("gw.lan.router", 1)], "вкладка несёт адрес"


@pytest.mark.parametrize("val", ["ow.<b>", "ow.192.0.2.300", "xx"])
async def test_a_button_not_in_form_asks_the_gateway(sockdir, val):
    async with _stand(sockdir, ON) as h:
        await h.press(kb.at(kb.ROUTER, 1, val))
        assert relayed(h) == [("gw.lan.router", 1)]
        assert _is(h, (rw.openwrt if val.startswith(rkeys.OW) else rw.mikrotik)(NET, ADDR))


async def test_the_address_is_where_the_gateway_stands_before_it_applied_anything(sockdir):
    seats = (Seat("198.51.100.0/24", "198.51.100.9"), Seat(NET, "192.0.2.77"))
    async with _stand(sockdir, ON, router=Router(net=None, addr=None, seats=seats)) as h:
        await h.press(ROUTER)
        assert _is(h, rw.mikrotik(NET, "192.0.2.77"))


async def test_an_unknown_address_is_a_placeholder_and_it_is_said(sockdir):
    async with _stand(sockdir, ON, router=Router(net=NET, addr=None)) as h:
        await h.press(ROUTER)
        assert _is(h, rw.mikrotik(NET, rw.PLACEHOLDER)) and f"(подставь {rw.PLACEHOLDER} в локальной подсети роутера):" in h.shown
        h.modules["gw.lan"].reset("router").refuse("router", *AWAY)
        await h.press(_buttons(h)[1])
        assert _is(h, rw.openwrt(NET, rw.PLACEHOLDER)) and len(relayed(h)) == 2, "адреса нет — вкладка спрашивает снова"


async def test_several_subnets_say_only_the_first_works_and_none_is_a_placeholder(sockdir):
    async with _stand(sockdir, replace(ON, lan_subnets=[NET, "198.51.100.0/24"])) as h:
        await h.press(ROUTER)
        assert rw.FIRST_ONLY in h.shown and _is(h, rw.mikrotik(NET, ADDR))
    async with _stand(sockdir, replace(ON, lan_subnets=[])) as h:
        await h.press(ROUTER)
        assert _is(h, rw.mikrotik(rw.NET_PLACEHOLDER, rw.PLACEHOLDER))


async def test_another_line_is_not_asked_and_says_to_update(sockdir):
    async with _stand(sockdir, replace(ON, usable=False)) as h:
        await h.press(ROUTER)
        assert words.OTHER_LINE in h.shown and _is(h, rw.mikrotik(NET, rw.PLACEHOLDER))


async def test_a_removed_gateway_opens_the_list_instead_of_the_commands(sockdir):
    async with _stand(sockdir, ON) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(ROUTER)
        assert h.answers[-1] == (Toast.no_slot, True) and "probe-list" in h.shown


@pytest.mark.parametrize("fresh", [True, False], ids=["net-written", "net-was-there"])
async def test_cancel_turns_the_mode_off_and_takes_back_what_yes_wrote(sockdir, fresh):
    async with (_bare(sockdir, NET) if fresh else _stand(sockdir)) as h:
        _checks(h)
        slots = h.modules["slots"]
        slots.reset("lan_mode").answer_with("lan_mode", lambda **_: slots.reset("get").answer_with("get", lambda slot: ON) and None)
        await h.press(ASK_ON)
        await h.press(YES_ON)
        assert h.shown.startswith(f"<b>{rw.TITLE_ON}</b>") and _is(h, rw.mikrotik(NET, ADDR)), "адрес узнал ещё вопрос"
        action = kb.ROUTER_NET if fresh else kb.ROUTER_ON
        assert _buttons(h)[-1] == kb.at(UNDO, 1, action).pack()
        await h.press(_buttons(h)[1])
        assert h.shown.startswith(f"<b>{rw.TITLE_ON}</b>") and _buttons(h)[-1] == kb.at(UNDO, 1, action).pack(), "вкладка помнит путь"
        await h.press(_buttons(h)[-1])
        assert _put(h)[-1] == (False, NET if fresh else None)
        assert h.answers[-1] == (rw.UNDONE, False) and "probe-vpn" in h.shown


async def test_cancel_of_a_mode_already_off_sends_nothing(sockdir):
    async with _stand(sockdir) as h:
        await h.press(kb.at(UNDO, 1, kb.ROUTER_NET))
        assert _put(h) == [] and h.answers[-1] == (rw.UNDONE_BEFORE, False) and "probe-vpn" in h.shown


# ── адреса в туннеле ─────────────────────────────────────────────────────────
async def test_tunnel_addresses_go_in_pages(sockdir):
    many = tuple(f"10.240.{n}.0/24" for n in range(25))
    async with _stand(sockdir, ON) as h:
        h.modules["gw.channel"].reset("server").answer_with("server", lambda: replace(SERVER, lan_virtual=many))
        await h.press(kb.at(kb.TUNNEL, 1))
        assert "10.240.0.0/24" in h.shown and "10.240.10.0/24" not in h.shown
        await h.press(PageCB(screen=ukeys.SCREEN, ref=1, page=2, back=kb.at(kb.TUNNEL, 1).pack()))
        assert "10.240.20.0/24" in h.shown and "10.240.19.0/24" not in h.shown
        assert {slot for _op, slot in relayed(h)} == {1}


async def test_no_tunnel_addresses_no_link_and_another_line_are_said(sockdir):
    async with _stand(sockdir, ON) as h:
        channel = h.modules["gw.channel"]
        channel.reset("server").answer("server", replace(SERVER, lan_virtual=()))
        await h.press(kb.at(kb.TUNNEL, 1))
        assert uw.EMPTY in h.shown
        channel.reset("server").refuse("server", *AWAY)
        await h.press(kb.at(kb.TUNNEL, 1))
        assert words.NO_LINK in h.shown and uw.EMPTY not in h.shown
    async with _stand(sockdir, replace(ON, usable=False)) as h:
        await h.press(kb.at(kb.TUNNEL, 1))
        assert words.OTHER_LINE in h.shown
