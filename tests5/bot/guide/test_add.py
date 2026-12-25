"""«➕ Устройство» внутри гайда: приглашение к имени, заведение и шаг с тем же вариантом подключения; отказы.

Цена ошибки: после потерянного ответа агента человек заводит второе такое же устройство; два имени подряд — два
устройства; гость заводит устройство в чужом профиле; после заведения пропадает «🎛 VPN в шторку».
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.bot import errors
from awgbot.bot.callbacks import DeviceCB, GuideCB
from awgbot.bot.states import AddDeviceGuide
from awgbot.render import chat
from awgbot.render.devices import creation
from awgbot.render.guide import pick, setup
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._entry import entry
from tests5.bot.devices._gen import device, lent, person
from tests5.bot.guide._stand import (FREE, FULL, NEW, answers, buttons, calls, fsm, press, say, screen, section,
                                     stale_said)

ASK = GuideCB(guide="connect", step=-1)
DEVICE = DeviceCB(action="open", device_id=1).pack()             # дверь списка устройств


async def test_a_lost_answer_of_the_add_is_the_list_and_the_dialog_stays_closed(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        f.devices.reset("add").refuse("add", "timeout", {})
        await press(s, dp, ASK)
        await say(s, dp, "Pad")
        assert await fsm(s, dp).get_state() is None, "после неизвестного исхода приглашение заново не открыто"
        assert errors.line("timeout") in screen(s) and DEVICE in screen(s), "список с причиной слоем"
        await say(s, dp, "Pad")
        assert len(f.devices.calls_of("add")) == 1, "имя после потерянного ответа второго устройства не заводит"


async def test_no_seat_at_the_add_is_the_list_with_how_many_to_delete(sockdir):
    seen = iter([FREE])
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)], seats=lambda: next(seen, FULL))
        f.devices.reset("add").refuse("add", "failed", {"why": "no_seat"})
        await press(s, dp, ASK)
        await say(s, dp, "Pad")
        assert fail(creation.full(3, 3)) in screen(s) and DEVICE in screen(s)
        assert await fsm(s, dp).get_state() is None


async def test_two_names_in_a_row_add_one_device(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        await press(s, dp, ASK)
        await asyncio.gather(say(s, dp, "Pad"), say(s, dp, "Pad"))
        assert len(f.devices.calls_of("add")) == 1


async def test_the_created_device_goes_to_its_setup_with_the_same_variant(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        await press(s, dp, GuideCB(guide="connect_apple", step=-1))
        assert await fsm(s, dp).get_state() == AddDeviceGuide.name.state
        s.tg.sent.clear()
        await say(s, dp, "Pad")
        (step,) = calls(s, "editMessageText")
        assert step.text == setup.text("Pad") and calls(s, "sendMessage") == [], "шаг — на месте ввода"
        assert GuideCB(guide="connect_apple", step=1, dev=NEW, kind="link").pack() in buttons(step.reply_markup)


async def test_what_was_surely_not_done_keeps_the_prompt_and_the_next_name_adds(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        f.devices.reset("add").refuse("add", "busy", {"why": "restart"}).answer("add", device(NEW, "Pad"))
        await press(s, dp, ASK)
        await say(s, dp, "Pad")
        assert await fsm(s, dp).get_state() == AddDeviceGuide.name.state
        await say(s, dp, "Pad")
        assert screen(s) == setup.text("Pad")


async def test_an_empty_name_asks_again_and_adds_nothing(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        await press(s, dp, ASK)
        assert rich.HR in screen(s) and pick.HEAD in screen(s), "ввод — слоем над выбором"
        await say(s, dp, "   ")
        assert fail(chat.NAME_EMPTY) in screen(s) and creation.NAME_HINT in screen(s)
        assert f.devices.calls_of("add") == [] and await fsm(s, dp).get_state() == AddDeviceGuide.name.state


async def test_a_full_profile_gets_how_many_to_delete_and_no_prompt(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, own=[device(1)], seats=lambda: FULL)
        await press(s, dp, ASK)
        assert answers(s) == [(toast_cap(creation.full(3, 3)), True)]
        assert await fsm(s, dp).get_state() is None and calls(s, "editMessageText") == []


async def test_a_guest_adds_nothing_and_his_old_button_is_stale(sockdir):
    async with entry(sockdir, person(lent(5), own=False)) as s:
        dp, f = await section(s, held=[lent(5)])
        await press(s, dp, ASK)
        assert stale_said(s) and f.devices.calls_of("seats") == []

