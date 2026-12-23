"""Отказы кнопок раздела «📱 Устройства» пользователя и гостя: устройства нет или оно не твоё — одна всплывашка
окном теми же словами у каждой кнопки, экран на месте, диалог не открыт; своё переданное другу владелец не
блокирует — отказ на открытии подтверждения теми же словами; снять нечего — свои слова, экран на месте.

Цена ошибки: разные слова на одно и то же пропавшее устройство (или выдача, что оно есть, но чужое); подтверждение
блокировки устройства, которым управляет друг; «разблокировано», когда своей блокировки не было.
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.bot.callbacks import BlockCB, DelDeviceCB, DeviceCB, FriendCB
from awgbot.proto.errors import ApiError
from awgbot.render.devices import card as card_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (GUEST, HELD, LENT, MINE, OWN, USER, answers, calls, dispatcher, edits, fsm,
                                              ops, press, section)

GONE = 99
USER_PRESSES = [DeviceCB(action="open", device_id=GONE), DeviceCB(action="connect_menu", device_id=GONE),
                BlockCB(target="dev", action="menu_block", ref=GONE), BlockCB(target="dev", action="menu_unblock", ref=GONE),
                DelDeviceCB(device_id=GONE, stage="ask")]
GUEST_PRESSES = [FriendCB(action="open", device_id=GONE), FriendCB(action="connect_menu", device_id=GONE),
                 BlockCB(target="dev", action="menu_block", ref=GONE), DelDeviceCB(device_id=GONE, stage="ask")]
SAID = [(toast_cap(Toast.no_device), True)]


@pytest.mark.parametrize("who, data", [*((USER, d) for d in USER_PRESSES), *((GUEST, d) for d in GUEST_PRESSES)],
                         ids=[*(f"user-{d.pack()}" for d in USER_PRESSES), *(f"guest-{d.pack()}" for d in GUEST_PRESSES)])
async def test_a_device_that_is_gone_is_one_alert_with_the_screen_in_place(who, data, sockdir):
    async with entry(sockdir, who) as s:
        await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, data)
        assert answers(s) == SAID and edits(s) == [], "одна всплывашка окном, экран на месте"
        assert await fsm(s, dp).get_state() is None, "диалог не открыт"
        assert ops(s, "blocks.device_block", "blocks.device_unblock", "devices.remove") == \
            (["blocks.device_unblock"] if data.pack().startswith("bl:dev:menu_unblock") else [])


async def test_a_device_that_is_not_yours_any_more_says_the_same_as_gone(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["devices"].reset("get").refuse("get", "denied", {"why": "owner"})
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, DeviceCB(action="open", device_id=OWN))
        assert answers(s) == SAID and edits(s) == []


async def test_the_owner_does_not_block_his_device_lent_to_a_friend(sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, BlockCB(target="dev", action="menu_block", ref=LENT))
        assert answers(s) == SAID and edits(s) == [], "отказ на открытии подтверждения, экран прежний"
        assert await fsm(s, dp).get_state() is None, "подтверждение не открыто"


@pytest.mark.parametrize("who, n", [(USER, OWN), (GUEST, HELD)], ids=["user", "guest"])
async def test_unblocking_what_you_did_not_block_is_its_own_alert(who, n, sockdir):
    async with entry(sockdir, who) as s:
        await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, BlockCB(target="dev", action="menu_unblock", ref=n))
        assert answers(s) == [(card_words.NOT_BLOCKED, True)] and edits(s) == []


@pytest.mark.parametrize("who, n", [(USER, OWN), (GUEST, HELD)], ids=["user", "guest"])
async def test_unblocking_your_own_block_lifts_only_it_and_shows_the_card(who, n, sockdir):
    async with entry(sockdir, who) as s:
        w = await section(s)
        w.closures[n] = MINE
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, BlockCB(target="dev", action="menu_unblock", ref=n))
        assert w.calls("blocks", "device_unblock") == [{"device": n, "reasons": ["user"]}], "снимается только своя"
        assert answers(s) == [(card_words.UNBLOCKED, False)] and len(edits(s)) == 1, "карточка на месте, всплывашка"
        pressed = [b.callback_data for m in calls(s, "editMessageText") for row in m.reply_markup.inline_keyboard
                   for b in row]
        assert BlockCB(target="dev", action="menu_unblock", ref=n).pack() not in pressed, \
            "кнопки снятия на карточке больше нет"


async def test_two_touches_of_unblock_do_not_say_there_was_nothing_to_lift(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.closures[OWN] = MINE
        dp = dispatcher(s)
        s.tg.sent.clear()
        lift = BlockCB(target="dev", action="menu_unblock", ref=OWN)
        await asyncio.gather(press(s, dp, lift), press(s, dp, lift))
        assert sorted(answers(s), key=str) == sorted([(card_words.UNBLOCKED, False), (None, None)], key=str)
        w.closures[OWN] = MINE                           # снова заблокировано — то же сообщение, снять можно
        await press(s, dp, lift)
        assert len(w.calls("blocks", "device_unblock")) == 2


async def test_a_refusal_of_the_agent_on_unblock_is_said_and_the_card_stays(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["blocks"].reset("device_unblock").raises("device_unblock", ApiError("busy", {}))
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, BlockCB(target="dev", action="menu_unblock", ref=OWN))
        assert len(answers(s)) == 1 and answers(s) != SAID and edits(s) == []
