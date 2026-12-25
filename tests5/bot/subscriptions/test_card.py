"""Экран «💳 Подписка» пользователя над подставным агентом: кнопка уведомления (отказ чтения оставляет кнопки уведомления
на месте; удача — кнопки гаснут, экран новым живым меню), ссылки `/start sub` и `/start sub-n` у пользователя, ссылка
администратора у пользователя экрана администратора не открывает; профиль экрана — всегда свой, из ответа входа.
Счёт дней идущей паузы для показа (`card._pausing`): сутки вверх, не больше взятого, не меньше нуля.

Цена ошибки: нажатие уведомления при отказе агента гасит его кнопку — повторить нечем; ссылка из уведомления
показывает главную вместо подписки; пользователь по чужой ссылке видит экран администратора; экран паузы говорит
«прошло 8 из 7 дней» или «-1».
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.subscription.model import Pause
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import screens
from awgbot.bot.agent import acting
from awgbot.bot.callbacks import Menu, NoteCB, PauseCB
from awgbot.bot.states import PauseDays
from awgbot.bot.handlers.client.subscriptions import card, common
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._entry import entry
from tests5.bot.subscriptions._stand import (MAIN, MID, OPEN, P, UID, WHO, calls, card_now, dispatcher, edits,
                                             fsm, press, say, section, sent)
from tests5.kit.tg import ok


async def test_the_note_button_dims_the_note_and_shows_the_card_as_a_new_menu(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        want = await card_now(s, dp)
        await dp.feed_update(s.bot, s.presses(UID, NoteCB(kind="sub").pack(), mid=MID))
        dimmed = calls(s, "editMessageReplyMarkup")
        assert [(m.message_id, m.reply_markup) for m in dimmed] == [(MID, None)], "кнопки уведомления гаснут"
        assert sent(s) == [want], "экран подписки — новым живым меню"
        assert calls(s, "editMessageText") == [], "текст уведомления остаётся как был"
        assert {c["profile"] for c in fakes.sub.calls_of("get")} == {P}


@pytest.mark.parametrize("refusal", ["no_profile", "busy"])
async def test_a_refused_read_keeps_the_note_buttons_for_a_repeat(sockdir, refusal):
    """Экран собирается до гашения: отказ чтения не трогает уведомление — нажать можно ещё раз."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("get")
        if refusal == "no_profile":
            fakes.sub.refuse("get", "failed", {"why": NO_PROFILE})
        else:
            fakes.sub.refuse("get", "busy", {})
        dp = dispatcher(s)
        await dp.feed_update(s.bot, s.presses(UID, NoteCB(kind="sub").pack(), mid=MID))
        assert calls(s, "editMessageReplyMarkup") == [] and sent(s) == []
        said = [(m.text, m.show_alert) for m in calls(s, "answerCallbackQuery")]
        assert len(said) == 1, f"на нажатие — один ответ: {said}"
        if refusal == "no_profile":
            assert said == [(toast_cap(common.GONE[NO_PROFILE]), True)]


@pytest.mark.parametrize("data", [NoteCB(kind="sub"), Menu(action="info")], ids=["note", "main"])
async def test_the_screen_closes_the_input_and_a_number_sent_after_it_pauses_nothing(sockdir, data):
    """Приглашение «Другое» погасло вместе с прежним меню: число, присланное после, паузу не ставит."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=P))
        await press(s, dp, PauseCB(action="other", ref=P))
        await press(s, dp, data, mid=MID + 7)
        assert await fsm(s, dp).get_state() is None and await fsm(s, dp).get_data() == {}
        await say(s, dp, "3")
        assert fakes.sub.calls_of("pause") == [], "число после экрана подписки — не пауза"


@pytest.mark.parametrize("data", [NoteCB(kind="sub"), Menu(action="info")], ids=["note", "main"])
async def test_a_refused_read_of_the_screen_keeps_the_input(sockdir, data):
    """Экран не собрался — прежний экран и его ввод на месте: число ставит паузу, как до нажатия."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=P))
        await press(s, dp, PauseCB(action="other", ref=P))
        fakes.sub.reset("get").refuse("get", "busy", {}).answer("get", OPEN)
        await press(s, dp, data, mid=MID + 7)
        assert await fsm(s, dp).get_state() == PauseDays.value.state
        await say(s, dp, "3")
        assert fakes.sub.calls_of("pause") == [{"profile": P, "days": 3}]


@pytest.mark.parametrize("payload", ["sub", "sub-n"])
async def test_the_link_of_the_user_opens_the_subscription(sockdir, payload):
    async with entry(sockdir, WHO) as s:
        s.tg.on("deleteMessage", ok(True))
        await section(s)
        dp = dispatcher(s)
        want = await card_now(s, dp)
        cmd = s.says(UID, f"/start {payload}")
        await dp.feed_update(s.bot, cmd)
        # ссылка из уведомления — новым сообщением: живое меню может быть далеко выше
        shown = (edits(s), sent(s))
        assert shown == (([want], []) if payload == "sub" else ([], [want])), "по ссылке — экран подписки, не главная"
        assert cmd.message.message_id in [m.message_id for m in calls(s, "deleteMessage")], "команда убрана"


async def test_the_link_of_a_vanished_profile_is_the_main(sockdir):
    """Вид `sub` при пропавшем профиле говорит «экрана нет»: главная новым меню, а не внутренняя ошибка."""
    async with entry(sockdir, WHO) as s:
        s.tg.on("deleteMessage", ok(True))
        fakes = await section(s)
        fakes.sub.reset("get").refuse("get", "failed", {"why": NO_PROFILE})
        await say(s, dispatcher(s), "/start sub")
        assert sent(s) == [MAIN]


async def test_the_subscription_view_of_a_vanished_profile_is_no_screen_and_other_refusals_go_up(sockdir):
    """Вид `sub` реестра: «профиля нет» — «экрана нет» (вызывающий покажет главную); прочий отказ — наружу, а не
    «экрана нет»: отказ чтения не превращается в пропавший профиль."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("get").refuse("get", "failed", {"why": NO_PROFILE}).refuse("get", "busy", {})
        clock = (await s.gate._marks("client"))["clock"]
        with acting(WHO.actor):
            assert await card._screen(0, who=WHO, link=s.link, clock=clock) is None
            with pytest.raises(RemoteError):
                await card._screen(0, who=WHO, link=s.link, clock=clock)


async def test_an_admin_link_of_a_user_opens_no_admin_screen(sockdir, monkeypatch):
    """У пользователя ссылки разбирает его разборщик: `cl-3` для него не экран — главная. Вид карточки профиля
    зарегистрирован для всех слов, и сборщик его здесь — заглушка, которая собралась бы: не пускает разбор ссылки."""
    built: list[int] = []

    async def admin_card(ref: int, **_: Any) -> tuple[str, InlineKeyboardMarkup]:
        built.append(ref)
        return "admin card", InlineKeyboardMarkup(inline_keyboard=[])
    monkeypatch.setitem(screens._BUILDERS, ("cl", None), admin_card)
    async with entry(sockdir, WHO) as s:
        s.tg.on("deleteMessage", ok(True))
        await section(s)
        await say(s, dispatcher(s), "/start cl-3")
        assert sent(s) == [MAIN]
        assert built == [], "экран администратора у пользователя не собирается"


async def test_the_screen_reads_the_own_profile_of_the_entry(sockdir):
    """Профиль экрана — из ответа входа: все чтения экрана — по своему профилю."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        await card_now(s, dispatcher(s))
        asked = [c["profile"] for f in [fakes.sub, *fakes.others.values()] for op in ("get", "month", "seats",
                 "profile", "subject") if op in f.ops() for c in f.calls_of(op)]
        assert asked and set(asked) == {P}


TZ = timezone(timedelta(hours=5))
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=TZ)
CLOCK = Clock(TZ, NOW)


def _pause(since: datetime, reserved: int, mode: str = "user") -> Pause:
    return Pause(mode=mode, since=Moment(since.isoformat()), reserved_days=reserved, until=None, frozen_s=0)


@pytest.mark.parametrize("ago, reserved, used", [
    (timedelta(hours=1), 7, 1),                      # первые сутки уже идут — день считается
    (timedelta(days=3), 7, 3),                       # ровно трое суток — три
    (timedelta(days=3, seconds=1), 7, 4),            # секунда сверх — четвёртые сутки
    (timedelta(days=30), 7, 7),                      # дольше взятого не бывает
    (timedelta(0), 7, 0),
    (-timedelta(days=2), 7, 0),                      # часы показа отстали от начала паузы — не меньше нуля
])
def test_the_days_of_a_running_pause_count_up_within_the_taken(ago, reserved, used):
    got = card._pausing(CLOCK, _pause(NOW - ago, reserved))
    assert got is not None and got.used == used, f"прошло {ago}: ждём {used} дн., а не {got}"
    assert got.reserved == reserved


def test_no_pause_is_no_pausing_and_the_owner_is_told_by_the_mode():
    assert card._pausing(CLOCK, None) is None
    assert card._pausing(CLOCK, _pause(NOW, 7)).own is True
    assert card._pausing(CLOCK, _pause(NOW, 7, "admin_fixed")).own is False, "пауза администратора — не своя"
