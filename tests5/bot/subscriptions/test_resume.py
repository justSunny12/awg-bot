"""«▶️ Снять паузу» и «⏱ Отсрочка» пользователя над подставным агентом.

Снятие: одно действие `subscription.resume` от человека чата по своему профилю (номер в кнопке не в счёт), экран
подписки на месте с итогом первой строкой; отказ `not_paused` и `denied{admin_pause}` — свои слова окном и нынешний
экран подписки на месте; прочий `denied` — слова входа (права перечитаны, главная, как у устаревшей кнопки), не
«паузу поставил администратор». Отсрочка: кнопка чужого профиля — «предложение неактуально» без действия;
`no_offer` — те же слова и кнопки уведомления прочь; удача — итог на месте уведомления без кнопок.

Цена ошибки: пользователь снимает паузу другого профиля по пересланной кнопке; при паузе администратора слышит
«не на паузе» и жмёт снова; отказ в правах выдаётся за паузу администратора; отсрочка берётся по чужому уведомлению,
а погасшее предложение остаётся с живой кнопкой.
"""
from __future__ import annotations

import pytest

from awgbot.agent.subscription.model import ADMIN_PAUSE, NO_OFFER, NOT_PAUSED
from awgbot.bot import show
from awgbot.bot.callbacks import GraceCB, PauseCB
from awgbot.render.subscriptions import grace as grace_words
from awgbot.render.subscriptions import resume as words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.subscriptions._stand import (GRACE, LIFTED, ME, MID, OPEN, P, PAUSED_SUB, WHO, answers, calls,
                                             card_now, dispatcher, edits, press, section,
                                             stale_said)


async def test_the_lift_is_one_action_of_the_chat_person_on_the_own_profile(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.current = lambda: OPEN if fakes.sub.calls_of("resume") else PAUSED_SUB
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="resume", ref=99))
        assert [c["profile"] for c in fakes.sub.calls_of("resume")] == [P]
        assert [a for op, a in s.agent.actors if op == "subscription.resume"] == [ME] and len(s.agent.keys) == 1
        clock = (await s.gate._marks("client"))["clock"]
        got, shown = answers(s), edits(s)
        assert got == [(Toast.pause_lifted, False)]
        assert shown == [show.noted(words.resumed_note(clock, LIFTED.days, LIFTED.end), await card_now(s, dp))]


@pytest.mark.parametrize("name, data, said", [
    ("failed", {"why": NOT_PAUSED}, Toast.not_paused),
    ("denied", {"why": ADMIN_PAUSE}, words.BY_ADMIN),
], ids=["not_paused", "admin_pause"])
async def test_a_lift_that_is_not_the_own_pause_says_why_and_shows_the_card(sockdir, name, data, said):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("resume").refuse("resume", name, data)
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="resume", ref=P))
        got, shown = answers(s), edits(s)
        assert got == [(toast_cap(said), True)]
        assert shown == [await card_now(s, dp)], "на месте прежней кнопки — нынешний экран подписки"


async def test_another_denial_of_the_lift_is_the_word_of_the_entry_not_the_admin_pause(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("resume").refuse("resume", "denied", {"why": "role"})
        await press(s, dispatcher(s), PauseCB(action="resume", ref=P))
        # вход перечитывает права и отвечает, как устаревшей кнопке: главная новым сообщением
        assert stale_said(s), "отказ в правах — словами входа"
        assert toast_cap(words.BY_ADMIN) not in [t for t, _ in answers(s)], "это не пауза администратора"
        assert edits(s) == []


async def test_a_grace_button_of_another_profile_is_stale_and_takes_nothing(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), GraceCB(action="take", ref=P + 1))
        assert answers(s) == [(toast_cap(grace_words.STALE), True)]
        assert fakes.sub.calls_of("grace_take") == [] and s.agent.keys == []
        assert calls(s, "editMessageReplyMarkup") == [] and edits(s) == []


async def test_no_offer_is_the_stale_words_and_the_note_buttons_go(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("grace_take").refuse("grace_take", "failed", {"why": NO_OFFER})
        await press(s, dispatcher(s), GraceCB(action="take", ref=P))
        assert answers(s) == [(toast_cap(grace_words.STALE), True)]
        assert [(m.message_id, m.reply_markup) for m in calls(s, "editMessageReplyMarkup")] == [(MID, None)]
        assert edits(s) == []


async def test_a_taken_grace_is_said_in_place_of_the_note_without_buttons(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), GraceCB(action="take", ref=P))
        clock = (await s.gate._marks("client"))["clock"]
        assert fakes.sub.calls_of("grace_take") == [{"profile": P}]
        assert [(m.message_id, m.text, m.reply_markup) for m in calls(s, "editMessageText")] == [
            (MID, grace_words.taken(clock, GRACE.until, GRACE.days), None)]
        assert [t for t, _ in answers(s)] == [grace_words.taken_toast(GRACE.days)]
