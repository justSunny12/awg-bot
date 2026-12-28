"""«⚙️ Настройки шлюза»: строки и двери экрана по прочитанному у сервера, имя пишет устройство, подпись и подсети — слот,
переспрос там, где агент молча изменил бы введённое, не принятое из подсетей названо, снятие — только из живого вопроса и
один раз, исход снятия по каждому отказу; шлюзу экран сам не звонит.

Цена ошибки: подпись записана обрезанной, а человек об этом не знает; стикер вместо текста стирает все подсети; второе
касание «Снять» снимает второй раз или отвечает «не вышло», когда шлюз уже снят; отказ маршрутизации выглядит как снятие.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.routing.model import Active
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import (LAN_NEEDED, LAN_REFUSED, NO_DEVICE, NO_SLOT, SWITCH, Delivery, Lan, LanPut,
                                      LanRefused, Peer, Peers, Removed, Space)
from awgbot.bot import screens
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.handlers.admin.gateways.setup import LABEL_KEEP, NAME_MOST
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import meta
from awgbot.render import chat
from awgbot.render.gateways import setup as words
from awgbot.render.gateways import terms as gw
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from awgbot.render.textfmt.fit import Step
from tests5.bot.gateways._stand import ORION, VEGA, WORKING, relayed, stand
from tests5.bot.profiles import _card

OPEN = GwSlotCB(action=kb.SETUP, slot=2)
ASK, YES = GwSlotCB(action="remove_ask", slot=2), GwSlotCB(action="remove_yes", slot=2)
NET = "192.168.1.0/24"
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
LAN = Lan(slot=2, nets=[], twins=[], addr=None, space=Space(problem=None, table_error="", issues=[]), resolver=None,
          peer_nets=[], lists=Delivery(state="none", why=None, at=None), peer_ack=None)
DEVICE = Device(id=12, profile=1, holder=None, name="Вега", address="192.0.2.12", iface="awg0", keyed=True, gateway=True,
                foreign=False, handover=False, pair=None, twin_of=None, visible=True, created_at="2026-09-15T12:00:00+05:00")
SERVED = {"slots": (slots_api.Api, ("lan", "label", "lan_nets", "peers", "lan_space", "remove")),
          "devices": (devices_api.Api, ("rename",))}
ANSWERS = {"slots": {"lan": LAN, "label": None, "peers": Peers(off="few", peers=[]), "lan_space": "10.240.0.0/12",
                     "lan_nets": LanPut(kept=[NET], refused=[], twins=[]), "remove": Removed(device=12, name="Вега")},
           "devices": {"rename": DEVICE}}


def _here(sockdir, **slots):
    return stand(sockdir, served=SERVED, answers={**ANSWERS, "slots": {**ANSWERS["slots"], **slots}})


def _under(h) -> list[str]:
    """Данные кнопок под последним показанным экраном."""
    shown = next(m for m in reversed(h.s.tg.sent) if m.__api_method__ == "editMessageText")
    return [b.callback_data for row in shown.reply_markup.inline_keyboard for b in row]


@pytest.fixture(autouse=True)
def gw_list(monkeypatch):
    """Список шлюзов пишет другой экран: здесь — его заглушка, чтобы видеть, что показан именно он."""
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))

    async def lst(_ref, **_):
        return rich.para("gw-list"), common.under(at_root=True)
    monkeypatch.setitem(screens._BUILDERS, (kb.LIST_KIND, ADMIN), lst)


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _said(h) -> list[tuple[str, bool]]:
    return [a for a in h.answers if a[0]]


# ── экран ────────────────────────────────────────────────────────────────────
async def test_the_screen_names_the_gateway_and_doors_its_fields_without_calling_the_gateway(sockdir):
    async with _here(sockdir) as h:
        await h.press(OPEN)
        datas = _datas(h)
        for action in (kb.IN_NAME, kb.IN_LABEL, kb.IN_NETS, kb.SSH, kb.JOIN, "remove_ask"):
            assert kb.at(action, 2).pack() in datas, action
        assert VEGA.label in h.shown and words.NO_NETS in h.shown and words.NO_TABLE not in h.shown
        assert relayed(h) == []


async def test_nets_show_two_and_count_the_rest_and_a_missing_table_is_said(sockdir):
    nets = ["192.168.1.0/24", "192.168.2.0/24", "10.1.0.0/16"]
    lan = replace(LAN, nets=nets, space=replace(LAN.space, table_error="RTNETLINK answers: File exists"))
    async with _here(sockdir, lan=lan) as h:
        await h.press(OPEN)
        assert all(f"<code>{n}</code>" in h.shown for n in nets[:2]) and nets[2] not in h.shown
        assert words.NO_TABLE in h.shown and "RTNETLINK" not in h.shown, "текст системы человеку не показывается"


async def test_without_a_device_there_is_no_name_row_and_another_line_gets_no_door_to_ssh(sockdir):
    odd = replace(VEGA, name="", usable=False)
    async with _here(sockdir, list=[ORION, odd]) as h:
        await h.press(OPEN)
        datas = _datas(h)
        assert kb.at(kb.IN_NAME, 2).pack() not in datas and kb.at(kb.SSH, 2).pack() not in datas
        assert words.UPDATE_FIRST in h.shown


async def test_foreign_strings_are_escaped(sockdir):
    odd = replace(VEGA, name="<b>Вега</b> & Co", label="<i>дача</i>")
    async with _here(sockdir, list=[ORION, odd]) as h:
        await h.press(OPEN)
        assert "<b>Вега</b>" not in h.shown and "&lt;b&gt;Вега&lt;/b&gt; &amp; Co" in h.shown
        assert "<i>дача</i>" not in h.shown
        await h.press(ASK)
        assert "<b>Вега</b>" not in h.shown


async def test_a_removed_gateway_opens_the_list(sockdir):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(OPEN)
        assert h.answers == [(Toast.no_slot, True)] and "gw-list" in h.shown


# ── имя, подпись ─────────────────────────────────────────────────────────────
async def test_the_name_goes_to_the_device_of_the_slot_and_a_bad_one_is_asked_again(sockdir):
    async with _here(sockdir) as h:
        dev = h.modules["devices"]
        await h.press(GwSlotCB(action=kb.IN_NAME, slot=2))
        await h.say("x" * (NAME_MOST + 1))
        assert dev.calls_of("rename") == [] and await h.waiting() and chat.name_long(NAME_MOST) in h.shown
        await h.say("NAS")
        assert dev.calls_of("rename") == [{"device": 12, "name": "NAS"}] and not await h.waiting()


async def test_a_name_for_a_device_that_is_gone_closes_the_input(sockdir):
    async with _here(sockdir) as h:
        h.modules["devices"].reset("rename").refuse("rename", "failed", {"why": NO_DEVICE})
        await h.press(GwSlotCB(action=kb.IN_NAME, slot=2))
        await h.say("NAS")
        assert not await h.waiting() and common.NO_DEVICE in h.shown


async def test_a_label_is_asked_again_rather_than_cut_and_spaces_count_as_the_agent_counts_them(sockdir):
    async with _here(sockdir) as h:
        slots = h.modules["slots"]
        await h.press(GwSlotCB(action="label", slot=2))           # кнопка сообщения до обновления — тот же ввод
        await h.say("д" * (LABEL_KEEP + 1))
        assert slots.calls_of("label") == [] and await h.waiting() and words.label_long(LABEL_KEEP) in h.shown
        await h.say("  дача   " + "у" * (LABEL_KEEP - 5))
        assert slots.calls_of("label") == [{"slot": 2, "label": "дача " + "у" * (LABEL_KEEP - 5)}]
        await h.press(GwSlotCB(action=kb.IN_LABEL, slot=2))
        await h.say("—")
        assert slots.calls_of("label")[-1] == {"slot": 2, "label": "—"}, "снять подпись — слово агента"


# ── подсети ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("transit, peers", [(False, False), (True, True)])
async def test_the_nets_prompt_offers_removal_only_without_vpn_behind_the_gateway(sockdir, transit, peers):
    near = Peers(off="", peers=[Peer(slot=1, twins=["10.240.0.0/24"])]) if peers else Peers(off="few", peers=[])
    async with _here(sockdir, list=[ORION, replace(VEGA, lan_mode=transit, lan_subnets=[NET])], peers=near) as h:
        await h.press(GwSlotCB(action="lan_nets", slot=2))
        asked = words.nets_ask([NET], transit=transit, peers=peers, space="10.240.0.0/12")
        assert await h.waiting() and all(block in h.shown for block in asked)
        other = words.nets_ask([NET], transit=not transit, peers=not peers, space="10.240.0.0/12")
        assert other[1] not in h.shown and other[2] not in h.shown


async def test_nets_go_as_typed_and_what_was_not_taken_is_named_with_why(sockdir):
    put = LanPut(kept=[NET], refused=[LanRefused(entry="<x>", why="format"),
                                      LanRefused(entry="10.0.2.0/24", why="twin", other=NET, twin="10.240.2.0/24",
                                                 other_twin="10.240.0.0/22")], twins=[])
    async with _here(sockdir, lan_nets=put) as h:
        await h.press(GwSlotCB(action=kb.IN_NETS, slot=2))
        await h.say(f"{NET} <x> 10.0.2.0/24")
        assert h.modules["slots"].calls_of("lan_nets") == [{"slot": 2, "text": f"{NET} <x> 10.0.2.0/24"}]
        assert await h.waiting() and "<code>&lt;x&gt;</code>" in h.shown and words.why("format") in h.shown
        assert words.why("twin", other=NET, twin="10.240.2.0/24", other_twin="10.240.0.0/22") in h.shown


@pytest.mark.parametrize("refusal, said", [
    (("failed", {"why": LAN_REFUSED, "refused": [{"entry": "203.0.113.0/24", "why": "public"}]}), words.why("public")),
    (("failed", {"why": LAN_NEEDED}), words.LAN_NEEDED),
], ids=["none-taken", "needed"])
async def test_a_refused_nets_write_keeps_the_input_and_says_why(sockdir, refusal, said):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("lan_nets").refuse("lan_nets", *refusal)
        await h.press(GwSlotCB(action=kb.IN_NETS, slot=2))
        await h.say("-")
        assert await h.waiting() and said in h.shown


async def test_an_empty_message_removes_nothing(sockdir):
    async with _here(sockdir) as h:
        await h.press(GwSlotCB(action=kb.IN_NETS, slot=2))
        await h.say("   ")
        assert h.modules["slots"].calls_of("lan_nets") == [] and await h.waiting()


# ── снять ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("listed, active, slot, kind", [
    ([ORION, VEGA], 1, 2, "standby"), ([ORION, VEGA], 1, 1, "active"), ([VEGA], None, 2, "last")])
async def test_the_question_names_what_removal_does_to_the_traffic(sockdir, listed, active, slot, kind):
    async with _here(sockdir, list=listed) as h:
        h.modules["routing"].reset("active").answer("active", Active(slot=active, switched_at=None, hold=None))
        await h.press(GwSlotCB(action="remove_ask", slot=slot))
        me = next(s for s in listed if s.id == slot)
        other = next((gw.name(s.id, s.name) for s in listed if s.id != slot), "")
        assert words.remove_ask(kind, gw.name(slot, me.name), other)[1] in h.shown
        assert h.modules["slots"].calls_of("remove") == []


@pytest.mark.parametrize("listed, last", [([ORION, VEGA], False), ([VEGA], True)])
async def test_removal_happens_once_and_ends_on_the_list(sockdir, listed, last):
    async with _here(sockdir, list=listed) as h:
        await h.press(ASK)
        await h.press(YES)
        assert "gw-list" in h.shown and (words.removed("Вега", last), False) in h.answers
        await h.press(YES)
        assert h.modules["slots"].calls_of("remove") == [{"slot": 2}]


async def test_yes_without_an_open_question_is_stale(sockdir):
    async with _here(sockdir) as h:
        await h.press(YES)
        assert h.modules["slots"].calls_of("remove") == [] and any(chat.STALE_MENU in a for a, _ in h.answers)


@pytest.mark.parametrize("refusal, said, alert, listed_", [
    (("failed", {"why": SWITCH}), words.NOT_SWITCHED, True, False),
    (("failed", {"why": NO_DEVICE}), common.NO_DEVICE, True, False),
    (HOST_DOWN, chat.HOST_SILENT, True, False),
    (("timeout", {}), chat.TIMED_OUT, True, False),
    (("failed", {"why": NO_SLOT}), words.ALREADY, False, True),
], ids=["switch", "no-device", "host", "unsure", "already"])
async def test_a_refused_removal_says_what_became_of_the_gateway(sockdir, refusal, said, alert, listed_):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("remove").refuse("remove", *refusal)
        await h.press(ASK)
        await h.press(YES)
        assert _said(h)[-1] == (toast_cap(said), alert)
        assert ("gw-list" in h.shown) is listed_ and (VEGA.name in h.shown) is not listed_
        assert not await h.waiting()


@pytest.mark.parametrize("deployed", [False, True])
async def test_the_last_gateway_takes_its_tab_away_at_once_unless_the_access_is_deployed(sockdir, deployed):
    """Вкладка снятого последнего шлюза вела бы на пустой экран до перезапуска бота; на развёрнутом доступе в ней
    подключают следующий."""
    async with _here(sockdir, list=[VEGA]) as h:
        await h.s.db.run(meta.set_gateways, True)
        h.s.gate.forget()
        tab = kb.root().pack()
        await h.press(OPEN)
        assert tab in _under(h)
        await h.press(ASK)
        h.modules["slots"].reset("list").answer("list", [])
        h.modules["routing"].reset("engine").answer("engine", replace(WORKING, provisioned=deployed, awake=deployed, working=False))
        await h.press(YES)
        assert await h.s.db.run(meta.gateways) is deployed
        await h.press(SetCB(sec="notify"))
        assert (tab in _under(h)) is deployed, "память входа держит прежний признак"


def test_with_a_third_gateway_the_question_does_not_promise_the_end_of_the_reserve():
    alone, among = (words.remove_ask("standby", "Вега", other)[1] for other in ("Орион", ""))
    assert "Орион" in alone and "Резерва не останется" not in among and "упадёт" not in among
    assert "другой шлюз" in words.remove_ask("active", "Вега", "")[1]


def test_a_long_path_keeps_the_gateway():
    steps = kb.path_of(2, "Вега-Север-2", (kb.SETUP, gw.SETUP_STEP))
    got = rich.path(*steps, Step(gw.step(gw.SSH)))
    assert "Вега-Се…" in got and kb.at(kb.CARD, 2).pack() in got and gw.SETUP_STEP in got
