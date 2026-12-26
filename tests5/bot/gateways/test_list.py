"""Корень «🛰 Шлюзы» и «🔗 Связь подсетей» над подставным агентом: что развёрнуто и включено — по `routing.engine`, молчащая
служба хоста не роняет экран и не красит его в 🟢; шлюзы строками — несущий трафик первым, «переключить» только у резерва,
который отвечает; шлюз другой линии выпусков без действий; открытая замена устройства важнее живости, новый шлюз — без
двери; «✅ Включить» — тот же тумблер, отказ «шлюзов нет» — словами; связь подсетей — шесть адресов на шлюз и дверь к
остальным, сам список страницами и по ссылке отправленных сообщений.

Цена ошибки: администратор видит «работает», когда службу хоста не спросить; жмёт «переключить» на молчащий резерв или
на шлюз, с которым сервер не говорит; считает включённым доступ, которому включиться не на чем; не находит адресов
подсетей, не вставших в строку; имя шлюза от человека ломает разметку экрана.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.routing.model import ENABLED, FAILOVER, NO_SLOTS, Active, Deploy, Lists, SlotHealth
from awgbot.agent.slots.model import Join, JoinHost, Peer, PeerNets
from awgbot.bot import links
from awgbot.bot.callbacks import GwSlotCB, PageCB, SetCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.store import meta
from awgbot.render.gateways import listing as words
from awgbot.render.gateways import peers as peer_words
from awgbot.render.gateways.terms import HERE, NEVER
from awgbot.render.remarks import routing_layer
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from awgbot.render.textfmt.base import num
from tests5.bot.gateways._stand import AT, ORION, VEGA, WORKING, stand
from tests5.bot.profiles import _card

OPEN = SetCB(sec=kb.ROOT)
ENABLE = SetCB(sec=kb.ROOT, act="toggle", key=ENABLED.key, val=kb.ON)
HOST_SILENT = {"via": "core", "op": "route.selfcheck", "code": "failed", "why": "", "detail": ""}
UNTIL = "2026-12-12T19:00:00+05:00"


def _health(slot: int, standing: str = "alive", verdict: str | None = "ok", bad_for: int = 0) -> SlotHealth:
    return SlotHealth(slot=slot, standing=standing, verdict=verdict, bad_for=bad_for,
                      down_since=None, up_streak=0, stable=False)


def _join(slot: int, kind: str, state: str, name: str, row: bool) -> Join:
    return Join(slot=slot, id="0123456789abcdef", kind=kind, state=state, name=name, row=row,
                version="5.0.0", kit=False, expires_at=UNTIL, hosts=[JoinHost(addr="198.51.100.10", host="orion")], left=2)


def _nets(slot: int, n: int) -> Peer:
    return Peer(slot=slot, twins=[f"10.{240 + slot}.{i}.0/24" for i in range(n)])


async def _shown(sockdir, *, routing=None, slots=None, **stored) -> str:
    async with stand(sockdir, answers={"routing": routing or {}, "slots": slots or {}}, **stored) as h:
        await h.press(OPEN)
        return h.shown


@pytest.mark.parametrize("engine, said, button, absent", [
    (dataclasses.replace(WORKING, provisioned=False, awake=False, enabled=False, working=False, why="not_provisioned"),
     words.NOT_DEPLOYED, kb.do(kb.ROOT, kb.PROVISION).pack(), "set:svc"),
    (dataclasses.replace(WORKING, provisioned=False, awake=False, working=False, why="provisioning",
                         deploy=Deploy("running", AT, None, None, None, None, None, None, "")),
     words.DEPLOYING, "", kb.do(kb.ROOT, kb.PROVISION).pack()),
    (dataclasses.replace(WORKING, awake=False, working=False, why="not_provisioned",
                         deploy=Deploy("failed", AT, AT, "base_link", None, None, None, None, "")),
     words.NOT_DEPLOYED, kb.do(kb.ROOT, kb.PROVISION).pack(), "set:svc"),
    (dataclasses.replace(WORKING, awake=False, working=False), words.ASLEEP, "set:svc:do:bot:",
     kb.do(kb.ROOT, kb.PROVISION).pack()),
    (dataclasses.replace(WORKING, enabled=False, working=False, why="disabled"), words.OFF, ENABLE.pack(), "set:rt_users"),
    (WORKING, words.WORKING, "set:rt_users:open::", ENABLE.pack()),
], ids=["unprovisioned", "deploying", "deploy-failed", "asleep", "off", "on"])
async def test_the_state_of_the_access_decides_the_head_and_its_one_action(sockdir, engine, said, button, absent):
    shown = await _shown(sockdir, routing={"engine": engine})
    datas = _card.datas(shown)
    assert said in shown and (not button or button in datas) and not any(d.startswith(absent) for d in datas)


async def test_the_restart_button_asks_the_service_section_first(sockdir):
    async with stand(sockdir, answers={"routing": {"engine": dataclasses.replace(WORKING, awake=False)}}) as h:
        await h.press(OPEN)
        await h.press("set:svc:do:bot:")
        assert "set:svc:do:bot!:" in _card.datas(h.shown), "перезапуск — только после вопроса"


async def test_a_silent_host_service_leaves_the_screen_open_and_unknown_is_not_working(sockdir):
    async with stand(sockdir, **{ENABLED.key: "true"}) as h:      # включён ли — говорит настройка
        h.modules["routing"].reset("engine").refuse("engine", "unavailable", HOST_SILENT)
        await h.press(OPEN)
        shown = h.shown
    assert words.UNKNOWN in shown and words.WORKING not in shown and GwSlotCB(action=kb.CARD, slot=1).pack() in _card.datas(shown)


async def test_a_failed_selfcheck_names_its_layer(sockdir):
    broken = dataclasses.replace(WORKING, working=False, why="selfcheck", layer="no_dnsmasq")
    shown = await _shown(sockdir, routing={"engine": broken})
    assert words.broken(routing_layer("no_dnsmasq")) in shown and words.WORKING not in shown


async def test_the_carrying_gateway_comes_first_and_only_an_answering_standby_offers_the_switch(sockdir):
    dead = [_health(1, "dead", "down", bad_for=3600), _health(2)]
    async with stand(sockdir, answers={"routing": {"active": Active(slot=2, switched_at=None, hold=None), "slots": dead}}) as h:
        await h.press(OPEN)
        datas = _card.datas(h.shown)
        assert datas.index(GwSlotCB(action=kb.CARD, slot=2).pack()) < datas.index(GwSlotCB(action=kb.CARD, slot=1).pack())
        assert not any(d.startswith("gws:switch_ask") for d in datas), "резерв молчит, несущему переключаться не на что"
        h.modules["routing"].reset("slots").answer("slots", [_health(2), _health(1, "unknown", None)])
        await h.press(OPEN)
        assert _card.datas(h.shown).count(kb.at(kb.SWITCH_ASK, 1, kb.FROM_LIST).pack()) == 1


async def test_a_gateway_of_another_release_line_offers_no_action(sockdir):
    other = dataclasses.replace(VEGA, usable=False)
    shown = await _shown(sockdir, slots={"list": [ORION, other]}, routing={"slots": [_health(1)]})
    assert words.OTHER_LINE in shown and not any(d.startswith("gws:switch_ask") for d in _card.datas(shown))


async def test_an_open_replacement_outranks_liveness_and_a_new_gateway_has_no_door(sockdir):
    joins = [_join(2, "replace", "connected", "Вега", True), _join(3, "new", "waiting", "<b>Новый</b>", False)]
    shown = await _shown(sockdir, slots={"joins": joins})
    datas = _card.datas(shown)
    assert words.CODE in shown and "&lt;b&gt;Новый" in shown and "<b>Новый" not in shown
    assert GwSlotCB(action=kb.CARD, slot=3).pack() not in datas and kb.at(kb.SWITCH_ASK, 2, kb.FROM_LIST).pack() not in datas


async def test_names_from_people_are_escaped(sockdir):
    odd = dataclasses.replace(ORION, name="<i>Орион</i>", label="a&b")
    shown = await _shown(sockdir, slots={"list": [odd, VEGA]})
    assert "&lt;i&gt;Орион" in shown and "<i>Орион" not in shown and "a&amp;b" in shown


async def test_the_enable_button_is_the_toggle_and_a_second_press_writes_the_same(sockdir):
    off = dataclasses.replace(WORKING, enabled=False, working=False, why="disabled")
    async with stand(sockdir, answers={"routing": {"engine": off}}) as h:
        await h.press(OPEN)
        assert ENABLE.pack() in _card.datas(h.shown)
        await h.press(ENABLE)
        await h.press(ENABLE)
        assert h.modules["routing"].calls_of("enabled_put") == [{"on": True}] * 2 and all(said for said, _ in h.answers[-2:])


async def test_enabling_without_gateways_says_why(sockdir):
    async with stand(sockdir) as h:
        h.modules["routing"].reset("enabled_put").refuse("enabled_put", "failed", {"why": NO_SLOTS})
        await h.press(ENABLE)
        assert h.answers == [(toast_cap(words.NO_SLOTS), True)]


async def test_a_toggle_without_a_position_is_stale_and_writes_nothing(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=kb.ROOT, act="toggle", key=ENABLED.key))
        assert h.answers == [(Toast.stale, True)] and h.modules["routing"].calls_of("enabled_put") == []


@pytest.mark.parametrize("listed, first", [([], True), ([ORION], False)], ids=["none", "one"])
async def test_no_gateway_and_one_gateway_offer_to_join_and_two_do_not(sockdir, listed, first):
    shown = await _shown(sockdir, slots={"list": listed}, routing={"slots": [_health(1)] if listed else []})
    assert kb.at(kb.JOIN, 0).pack() in _card.datas(shown)
    assert (words.ABOUT in shown) is first and (words.alone(ORION.name) in shown) is not first
    two = await _shown(sockdir)
    assert kb.at(kb.JOIN, 0).pack() not in _card.datas(two)


async def test_a_new_gateway_joining_holds_back_the_spare_button(sockdir):
    shown = await _shown(sockdir, slots={"list": [ORION], "joins": [_join(2, "new", "waiting", "Вега", False)]},
                         routing={"slots": [_health(1)]})
    assert kb.at(kb.JOIN, 0).pack() not in _card.datas(shown)


async def test_failover_off_warns_and_the_note_says_switch_by_hand(sockdir):
    shown = await _shown(sockdir, **{FAILOVER.key: "false"})
    assert rich.para(words.AUTO_OFF) in shown and words.NOTE_HAND.split("\n")[1] in shown
    assert SetCB(sec=kb.ROOT, act="toggle", key=FAILOVER.key, val=kb.ON).pack() in _card.datas(shown)


async def test_the_lists_say_when_they_were_updated_and_the_switch_has_no_guessed_hand(sockdir):
    never = await _shown(sockdir)
    fresh = await _shown(sockdir, routing={"lists": Lists(count=12345, updated_at=AT, sources=[]),
                                           "active": Active(slot=1, switched_at=AT, hold=None)})
    assert NEVER in never and words.SWITCHED not in never
    assert NEVER not in fresh and num(12345) in fresh and words.SWITCHED in fresh and ", авто" not in fresh


@pytest.mark.parametrize("state, said", [("off", words.PEERS_OFF), ("few", words.PEERS_FEW)])
async def test_no_peer_link_says_why_in_the_list_and_on_its_own_screen(sockdir, state, said):
    async with stand(sockdir, answers={"slots": {"peer_nets": PeerNets(state=state, slots=[])}}) as h:
        await h.press(OPEN)
        assert said in h.shown
        await h.press(kb.at(kb.PEERS, 0))
        assert (peer_words.OFF if state == "off" else peer_words.FEW) in h.shown


async def test_six_addresses_of_a_gateway_are_shown_and_the_rest_are_behind_a_door(sockdir):
    peers = PeerNets(state="ok", slots=[_nets(1, 8), _nets(2, 1)])
    async with stand(sockdir, answers={"slots": {"peer_nets": peers}}) as h:
        await h.press(OPEN)
        listed = h.shown
        assert peers.slots[0].twins[5] in listed and peers.slots[0].twins[6] not in listed
        assert _card.datas(listed).count(kb.at(kb.PEERS, 0).pack()) == 1, "дверь — только у шлюза с хвостом"
        await h.press(kb.at(kb.PEERS, 0))
        assert peers.slots[0].twins[7] in h.shown and GwSlotCB(action=kb.CARD, slot=2).pack() in _card.datas(h.shown)
        await h.say("/start list-peernets")
        assert peers.slots[0].twins[7] in h.shown


async def test_the_peer_list_turns_pages_and_remembers_the_page(sockdir):
    many = [dataclasses.replace(ORION, id=n, name=f"gw{n}") for n in range(1, 14)]
    peers = PeerNets(state="ok", slots=[_nets(n, 1) for n in range(1, 14)])
    async with stand(sockdir, answers={"slots": {"list": many, "peer_nets": peers}}) as h:
        await h.press(kb.at(kb.PEERS, 0))
        assert "gw10" in h.shown and "gw11" not in h.shown
        turn = PageCB(screen=kb.PEERS_KIND, ref=0, page=1, back=kb.at(kb.PEERS, 0).pack()).pack()
        assert turn in _card.datas(h.shown)
        await h.press(turn)
        assert "gw11" in h.shown and "gw10" not in h.shown
        await h.press(kb.at(kb.PEERS, 0))
        assert "gw13" in h.shown, "страница помнится"


@pytest.mark.parametrize("gateways", [True, False])
async def test_the_path_ends_at_the_root_once(sockdir, gateways):
    async with stand(sockdir) as h:
        await h.s.db.run(meta.set_gateways, gateways)
        h.s.gate.forget(None)
        await h.press(OPEN)
        assert h.shown.startswith(rich.path(*kb.path(gateways))) and h.shown.count(f"{HERE}</b>") == 1


def test_the_old_link_to_the_peer_list_opens_its_screen():
    assert links.parse_admin("list-peernets") == (kb.PEERS_KIND, 0)
