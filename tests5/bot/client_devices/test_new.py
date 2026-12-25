"""«➕ Устройство» пользователя: без места — всплывашка «удали N» и диалог не открыт; себе — одно `devices.add` из
открытого диалога и «✅ Устройство создано» с рядом выдачи; другу — имя, затем пресет или своё число: одно
`people.device_limited` с пределом и `devices.handover` нового устройства, приглашение и завершитель. Пресет без
открытого диалога и второй пресет — устаревшая кнопка. Отказ заведения — список устройств с причиной; исход неизвестен — тоже,
диалог закрыт. Код не вышел — карточка нового устройства с отказом. Переключатель без диалога — добавление заново.

Цена ошибки: второе устройство двойным нажатием или повтором после потерянного ответа; устройство другу без
приглашения и без слов; добавление сверх лимита мест.
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.agent.devices.model import Seat
from awgbot.bot import errors
from awgbot.bot.callbacks import DeviceCB, PresetCB
from awgbot.bot.inputs import GB, TRAFFIC_GB_MAX
from awgbot.proto.errors import ApiError
from awgbot.render.devices import card, creation, invite, limit as limit_words, terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (P, USER, answers, dispatcher, edits, fsm, press, say, section, sent,
                                              stale_said)

ADD, FRIEND = DeviceCB(action="add"), DeviceCB(action="add_friend")


def preset(val: int) -> PresetCB:
    return PresetCB(kind="devlimit", ref=0, val=val)


async def test_no_seat_is_an_alert_and_no_dialog(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.seat = Seat(profile=P, used=4, limit=3, free=False)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, ADD)
        assert answers(s) == [(toast_cap(creation.full(4, 3)), True)] and edits(s) == []
        assert await fsm(s, dp).get_state() is None


async def test_a_name_for_yourself_adds_once_and_offers_the_settings(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap = 50 * GB
        dp = dispatcher(s)
        await press(s, dp, ADD)
        s.tg.sent.clear()
        await say(s, dp, "tablet")
        await say(s, dp, "tablet")
        assert w.calls("devices", "add") == [{"profile": P, "name": "tablet", "add_slot": False}]
        assert sent(s) == [creation.created("tablet", 50 * GB)]
        buttons = [b.callback_data for row in s.tg.sent[-1].reply_markup.inline_keyboard for b in row]
        assert DeviceCB(action="gen_link", device_id=11).pack() in buttons


@pytest.mark.parametrize("steps", [["tablet"], [FRIEND, "mom", preset(10)], [FRIEND, "mom", preset(-1), "10"]],
                         ids=["self", "friend-preset", "friend-number"])
async def test_two_touches_at_once_add_one_device(steps, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)

        def go(x):
            return say(s, dp, x) if isinstance(x, str) else press(s, dp, x)
        await press(s, dp, ADD)
        for x in steps[:-1]:
            await go(x)
        had = len(w.devices)
        await asyncio.gather(go(steps[-1]), go(steps[-1]))
        assert len(w.devices) == had + 1 and len(w.calls("devices", "handover")) == (1 if len(steps) > 1 else 0)


async def test_a_limit_above_the_profile_keeps_the_way_to_a_friend(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await _friend_named(s, dp)
        w.cap = 30 * GB                                  # предел поставили, пока стоял экран пресетов
        s.tg.sent.clear()
        await press(s, dp, preset(50))
        assert answers(s) == [(fail(creation.over(30 * GB)), True)] and edits(s) == [] and sent(s) == []
        await press(s, dp, preset(10))
        assert [c["name"] for c in w.calls("people", "device_limited")] == ["mom", "mom"]
        assert len(w.calls("devices", "handover")) == 1


@pytest.mark.parametrize("refusal, note", [(ApiError("timeout", {}), errors.line("timeout")),
                                           (ApiError("failed", {"why": "no_seat"}), fail(creation.full(3, 3)))],
                         ids=["timeout", "no_seat"])
async def test_a_refused_add_leads_to_the_devices_with_the_reason(refusal, note, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ADD)
        w.fakes["devices"].reset("add").raises("add", refusal)
        w.seat = Seat(profile=P, used=3, limit=3, free=False)
        s.tg.sent.clear()
        await say(s, dp, "tablet")
        assert len(got := edits(s)) == 1 and rich.HR + rich.para(note) in got[0] and await fsm(s, dp).get_state() is None
        assert len(w.calls("devices", "add")) == 1


async def _friend_named(s, dp) -> None:
    await press(s, dp, ADD)
    await press(s, dp, FRIEND)
    await say(s, dp, "mom")


async def test_a_preset_for_a_friend_adds_with_the_limit_and_sends_the_invite_once(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await _friend_named(s, dp)
        assert sent(s)[-1] == limit_words.new_screen("mom", 0)
        assert w.calls("devices", "add") == [] and w.calls("people", "device_limited") == []
        s.tg.sent.clear()
        await press(s, dp, preset(10))
        assert w.calls("people", "device_limited") == [{"profile": P, "name": "mom", "limit": 10 * GB}]
        assert w.calls("devices", "handover") == [{"device": 11}]
        got = sent(s)
        assert len(got) == 2 and "DUMMYCODE1" in got[0] and got[1] == invite.sent("mom")
        s.tg.sent.clear()
        await press(s, dp, preset(10))
        assert len(w.calls("people", "device_limited")) == 1 and stale_said(s)


async def test_a_preset_without_the_open_dialog_adds_nothing(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, preset(10))
        assert w.calls("people", "device_limited") == [] and stale_said(s)


@pytest.mark.parametrize("refusal", [ApiError("timeout", {}), ApiError("unavailable", {"why": "closed"})],
                         ids=["timeout", "closed"])
async def test_a_code_not_issued_shows_the_card_of_the_new_device(refusal, sockdir, monkeypatch):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["devices"].reset("handover").raises("handover", refusal)
        if refusal.name == "unavailable":
            monkeypatch.setattr(errors, "kind_of", lambda e: "agent")   # своё закрытое соединение, а не отказ агента
        dp = dispatcher(s)
        await _friend_named(s, dp)
        s.tg.sent.clear()
        await press(s, dp, preset(10))
        assert 11 in w.devices and len(w.calls("people", "device_limited")) == 1
        assert answers(s) == [(toast_cap(errors.said("timeout")), True)] and sent(s) == []
        assert card.INVITED not in edits(s)[0] and "mom" in edits(s)[0], "карточка нового устройства, а не главная"


async def test_a_new_device_of_a_closed_profile_is_not_handed_over_and_the_card_says_so(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["devices"].reset("handover").refuse("handover", "failed", {"why": "withheld"})
        dp = dispatcher(s)
        await _friend_named(s, dp)
        s.tg.sent.clear()
        await press(s, dp, preset(10))
        assert answers(s) == [(toast_cap(terms.UNSENT), True)] and "mom" in edits(s)[0] and sent(s) == []


async def test_a_number_above_the_profile_asks_again_and_a_number_adds(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap = 50 * GB
        dp = dispatcher(s)
        await _friend_named(s, dp)
        await press(s, dp, preset(-1))
        s.tg.sent.clear()
        await say(s, dp, str(TRAFFIC_GB_MAX + 1))
        assert sent(s) == [fail(limit_words.BAD_NUMBER)] and w.calls("people", "device_limited") == []
        s.tg.sent.clear()
        await say(s, dp, "60")
        assert sent(s) == [fail(creation.over(50 * GB))] and w.calls("devices", "handover") == []
        await say(s, dp, "20")
        assert w.calls("people", "device_limited")[-1] == {"profile": P, "name": "mom", "limit": 20 * GB}
        assert len(w.calls("devices", "handover")) == 1


async def test_the_toggle_without_the_dialog_starts_over_for_yourself(sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, FRIEND)
        assert edits(s) == [creation.prompt(2, 5)]
