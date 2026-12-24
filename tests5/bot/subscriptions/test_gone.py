"""«Профиля нет» в разделе «💳 Подписка» пользователя над подставным агентом: каждое нажатие раздела (экран с главной и
из уведомления, «⏸️ Пауза», пресет, «✏️ Другое», «⬅️ Отмена» выбора, снятие, отсрочка) — одна всплывашка из таблицы
раздела, экран не перерисован; ввод числа при пропавшем профиле — диалог закрыт, главная. Действие удалось, а экран
подписки после него не собрался (профиль пропал в ту же секунду) — главная с итогом первой строкой: исход сказан.

Цена ошибки: пропавший профиль на одной кнопке — «не найден», на соседней — внутренняя ошибка; пауза или снятие
выполнены, а человек видит отказ и повторяет действие.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, show
from awgbot.bot.callbacks import GraceCB, Menu, NoteCB, PauseCB
from awgbot.bot.handlers.client.subscriptions import common, pause
from awgbot.proto.errors import ApiError
from awgbot.render.subscriptions import pause as pause_words
from awgbot.render.subscriptions import resume as resume_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.subscriptions._stand import (DONE, LIFTED, MAIN, P, UNTIL, WHO, answers, calls, dispatcher, edits,
                                             fsm, press, say, section)

PRESSES: list[Any] = [Menu(action="info"), NoteCB(kind="sub"), PauseCB(action="ask", ref=P),
                      PauseCB(action="pick", ref=P, days=7), PauseCB(action="other", ref=P),
                      PauseCB(action="cancel", ref=P), PauseCB(action="resume", ref=P), GraceCB(action="take", ref=P)]
OPS = ("get", "rules", "pause", "resume", "resume_code", "grace_take")


def _gone(fakes: Any) -> None:
    for op in OPS:
        fakes.sub.reset(op).refuse(op, "failed", {"why": NO_PROFILE})


@pytest.mark.parametrize("data", PRESSES, ids=[d.pack() for d in PRESSES])
async def test_every_press_of_the_section_says_the_one_toast_of_no_profile(sockdir, data):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        _gone(fakes)
        dp = dispatcher(s)
        # выбор дней открыт: пресет доходит до действия, а не до ответа устаревшей кнопки
        await dialog.opened(fsm(s, dp), pause.PAUSE, P)
        await press(s, dp, data)
        assert answers(s) == [(toast_cap(common.GONE[NO_PROFILE]), True)]
        assert edits(s) == [] and calls(s, "sendMessage") == [] and calls(s, "editMessageReplyMarkup") == []
        assert s.main == [], "не устаревшая кнопка"


async def test_a_number_typed_for_a_vanished_profile_closes_the_dialog_with_the_main(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=P))
        await press(s, dp, PauseCB(action="other", ref=P))
        _gone(fakes)
        s.tg.sent.clear()
        await say(s, dp, "3")
        assert [m.text for m in calls(s, "sendMessage")] == [MAIN]
        assert fakes.sub.calls_of("pause") == []
        assert await fsm(s, dp).get_state() is None and await fsm(s, dp).get_data() == {}


def _gone_after(fakes: Any, op: str) -> None:
    """Подписка читается, пока действия не было; после него профиля нет."""
    def get(profile: int) -> Any:
        if fakes.sub.calls_of(op):
            raise ApiError("failed", {"why": NO_PROFILE})
        return fakes.base
    fakes.sub.reset("get").answer_with("get", get)


async def test_a_pause_whose_card_is_not_built_after_it_is_still_said_on_the_main(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.base = fakes.current()
        _gone_after(fakes, "pause")
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=P))
        s.tg.sent.clear()
        await press(s, dp, PauseCB(action="pick", ref=P, days=7))
        clock = (await s.gate._marks("client"))["clock"]
        assert len(fakes.sub.calls_of("pause")) == 1
        assert edits(s) == [show.noted(pause_words.paused_note(clock, UNTIL), MAIN)]
        assert answers(s) == [(pause_words.paused_toast(DONE.reserved_days), False)]


async def test_a_typed_pause_whose_card_is_not_built_after_it_is_still_said_on_the_main(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.base = fakes.current()
        _gone_after(fakes, "pause")
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=P))
        await press(s, dp, PauseCB(action="other", ref=P))
        s.tg.sent.clear()
        await say(s, dp, "3")
        clock = (await s.gate._marks("client"))["clock"]
        assert [m.text for m in calls(s, "sendMessage")] == [show.noted(pause_words.paused_note(clock, UNTIL), MAIN)]


async def test_a_lift_whose_card_is_not_built_after_it_is_still_said_on_the_main(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.base = fakes.current()
        _gone_after(fakes, "resume")
        await press(s, dispatcher(s), PauseCB(action="resume", ref=P))
        clock = (await s.gate._marks("client"))["clock"]
        assert edits(s) == [show.noted(resume_words.resumed_note(clock, LIFTED.days, LIFTED.end), MAIN)]
        assert answers(s) == [(Toast.pause_lifted, False)]

