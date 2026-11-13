"""VPN-транзит, локальные подсети и пинг карточки слота на подставном агенте: действия — операции
агента от нажавшего под ключом события, отказы — словами реестра по коду.

- «Включить» VPN-транзит — одно действие `slots.lan_mode` с целью из кнопки, затем рецепт роутера и
  всплывашка «применится по каналу»; отказ агента — всплывашка с прежними словами, экран не тронут;
- ввод подсетей — одно действие `slots.lan_nets` с текстом, как его прислали; итог — карточка с
  отчётом: взятое и не взятое с прежней причиной по коду; «ни одной годной» — переспрос с прежним
  «не принято: …», ввод открыт;
- «📡 Пинг» — действие `slots.ping`, ответ — строкой пинга во всплывашке.

Цена ошибки: действие мимо агента — без прав и журнала; причина подсети другими словами —
администратор не узнаёт, что поправить; закрытый ввод после отказа — следующая строка уйдёт в чат.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.slots import model as sm
from awgbot.agent.slots.acts import model as acts
from awgbot.bot import texts
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.texts.refusals import slots as words
from awgbot.render.textfmt import addr_codes
from tests.e2e import test_fakeagent_settings_slots as _cards
from tests.e2e.test_fakeagent_settings_slots import ACTOR, _acts, _bodies, _toasts

pytestmark = pytest.mark.e2e

NETS = ["192.168.1.0/24"]

fake = _cards.fake
world = _cards.world


def _with_nets(fake, *, lan_mode: bool = False) -> sm.Card:
    card = fake.samples["slots.card"]
    row = card.rows[0]
    gw = replace(row.gateway, lan_subnets=list(NETS), lan_mode=lan_mode)
    return replace(card, rows=[replace(row, gateway=gw)])


async def test_turning_transit_on_is_one_agent_act_and_the_router_recipe(world, fake):
    chat, _counting, _former = world
    fake.answer("slots.card", _with_nets(fake))
    await chat.press(GwSlotCB(action="lan_yes", slot=1, val="1").pack())
    assert _acts(fake) == [("slots.lan_mode", ACTOR, {"slot": 1, "on": True})]
    assert _toasts(chat)[-1].startswith("VPN-транзит включён: ")
    assert "Роутер" in _bodies(chat)[-1] or "роутер" in _bodies(chat)[-1]


async def test_a_refused_transit_is_the_former_words_and_no_screen(world, fake):
    chat, _counting, _former = world
    fake.answer("slots.card", _with_nets(fake))
    fake.refuse("slots.lan_mode", "failed", {"why": "no_device"})
    await chat.press(GwSlotCB(action="lan_yes", slot=1, val="1").pack())
    assert _toasts(chat) == [words.NO_DEVICE] and _bodies(chat) == []


async def test_the_subnets_go_as_typed_and_the_card_reports_by_code(world, fake):
    chat, _counting, _former = world
    await chat.press(GwSlotCB(action="lan_nets", slot=1).pack())
    fake.answer("slots.lan_nets", acts.LanPut(kept=list(NETS), refused=[acts.LanRefused(entry="8.8.8.0/24", why="public")],
                                              twins=[sm.Twin(real=NETS[0], twin="10.240.1.0/24")]))
    fake.answer("slots.card", _with_nets(fake))
    text = "192.168.1.0/24  8.8.8.0/24"
    await chat.say(text)
    assert _acts(fake) == [("slots.lan_nets", ACTOR, {"slot": 1, "text": text})]
    body = _bodies(chat)[-1]
    why = addr_codes(words.lan_why(acts.LanRefused(entry="", why="public")))
    assert "✅ Подсети" in body and f"• <code>8.8.8.0/24</code> — {why}" in body, body


async def test_nothing_good_asks_again_with_the_former_sentence(world, fake):
    chat, _counting, _former = world
    await chat.press(GwSlotCB(action="lan_nets", slot=1).pack())
    fake.refuse("slots.lan_nets", "failed", {"why": "lan_refused", "refused": [
        {"entry": "8.8.8.0/24", "why": "public", "other": "", "twin": "", "other_twin": ""}]})
    await chat.say("8.8.8.0/24")
    assert "⚠️ не принято: <code>8.8.8.0/24</code> — нужна частная подсеть" in _bodies(chat)[-1], _bodies(chat)[-1]
    fake.answer("slots.lan_nets", acts.LanPut(kept=list(NETS), refused=[], twins=[]))
    fake.answer("slots.card", _with_nets(fake))
    await chat.say(NETS[0])
    assert [op for op, _a, _p in _acts(fake)] == ["slots.lan_nets", "slots.lan_nets"], "ввод закрылся после отказа"


async def test_the_ping_button_is_an_agent_act_and_a_toast(world, fake):
    chat, _counting, _former = world
    fake.answer("slots.ping", 37)
    await chat.press(GwSlotCB(action="ping", slot=1).pack())
    assert ("slots.ping", ACTOR, {"slot": 1}) in _acts(fake)
    assert _toasts(chat)[-1] == texts.ping_line(37).replace("<code>", "").replace("</code>", "")
