"""Взятый диалог и шаги периода: отказ агента возвращает метку только своему диалогу — открытый или закрытый за время
ожидания диалог остаётся как есть, кнопки старого — устаревшие; отказ чтения карточки на кнопке окончания периода слой
не закрывает — повтор пишет даты один раз; кнопка шага начала на шаге окончания и кнопка периода под шагом другого
диалога — устаревшие; тумблер остатка закрытого экрана продления в срок не проваливается; тумблер «уведомить»
пропавшего профиля — «профиля нет», и у живого слоя, и у закрытого: «объекта нет» говорится прежде «кнопка устарела».

Цена ошибки: отказ агента гасит кнопки нового экрана и оживляет кнопки старого с данными по умолчанию; повтор
«Бессрочно» после сбоя чтения отвечает «устарела», а ввод даты всё равно пишет; двойной тап «Не менять» начала пишет
даты без выбора окончания; кнопка периода действует из экрана имени.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from awgbot.bot.callbacks import ClientCB, PeriodCB
from awgbot.bot.handlers.admin.profiles import common
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.render import chat
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.bot.profiles.test_extend import UID, P, _dp, _press, _section, cards, mains  # noqa: F401 — фикстура

EXTEND = ClientCB(action="extend", client_id=P)
TERM = PeriodCB(kind="month", ctx="extend", ref=P, keep=1)
NOTIFY = ClientCB(action="ntf_extend", client_id=P)
PERIOD = ClientCB(action="edit_period", client_id=P)
KEEP_START = ClientCB(action="period_keep_start", client_id=P)


def _said(s) -> list[str | None]:
    return [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]


def _stale(s) -> bool:
    return chat.STALE_MENU in _said(s)


def _ctx(s, dp) -> Any:
    return dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)


@pytest.mark.parametrize("meanwhile", ["another_dialog", "cleared"])
async def test_a_refusal_after_the_dialog_changed_meanwhile_leaves_the_label_of_the_new_one(sockdir, meanwhile):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, EXTEND)
        entered, go = threading.Event(), threading.Event()

        def held(**_: Any) -> Any:
            entered.set()
            go.wait(LIMIT_S)
            raise ApiError("busy", {})
        sub.reset("extend").answer_with("extend", held)
        first = asyncio.ensure_future(_press(s, dp, TERM))
        try:
            await until(entered.is_set)
            if meanwhile == "another_dialog":
                await _press(s, dp, PERIOD)
            else:
                await _ctx(s, dp).clear()
        finally:
            go.set()
            await first
        s.tg.sent.clear()
        if meanwhile == "another_dialog":
            await _press(s, dp, ClientCB(action="ntf_period", client_id=P))
            assert not _stale(s), "отказ прежнего действия погасил кнопки нового экрана"
        await _press(s, dp, NOTIFY)
        assert _stale(s), "отказ оживил кнопки прежнего экрана"
        assert len(sub.calls_of("extend")) == 1


@pytest.mark.parametrize("button", ["period_never_end", "period_keep_end"])
async def test_a_refused_read_at_the_end_keeps_the_dialog_and_the_repeat_writes_once(sockdir, cards, button):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, PERIOD)
        await _press(s, dp, KEEP_START)
        cards.plan.append(RemoteError("busy", {}))
        end = ClientCB(action=button, client_id=P)
        await _press(s, dp, end)
        assert sub.calls_of("dates_put") == []
        s.tg.sent.clear()
        await _press(s, dp, end)
        assert not _stale(s)
        assert len(sub.calls_of("dates_put")) == 1


async def test_a_double_tap_on_keep_of_the_start_writes_nothing_and_the_second_is_stale(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, PERIOD)
        await _press(s, dp, KEEP_START)
        s.tg.sent.clear()
        await _press(s, dp, KEEP_START)
        assert _stale(s)
        assert sub.calls_of("dates_put") == []


async def test_a_period_button_under_the_step_of_another_dialog_is_stale(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, PERIOD)
        await _press(s, dp, ClientCB(action="edit_name", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, KEEP_START)
        assert _stale(s)
        assert sub.calls_of("dates_put") == []


async def test_the_remainder_toggle_of_a_closed_screen_is_stale_and_never_reaches_the_term(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, EXTEND)
        await _ctx(s, dp).clear()
        read: list[int] = []
        real = common.profile

        async def spy(link: Any, n: int) -> Any:
            read.append(n)
            return await real(link, n)
        monkeypatch.setattr(common, "profile", spy)
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="keep_tgl", ctx="extend", ref=P, keep=0))
        assert _stale(s)
        assert read == [] and sub.calls_of("extend") == []


async def test_the_notify_toggle_of_a_vanished_profile_says_there_is_no_profile(sockdir, cards):
    async with entry(sockdir) as s:
        await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, EXTEND)
        cards.always = _card.GONE
        s.tg.sent.clear()
        await _press(s, dp, NOTIFY)
        assert _said(s) == [toast_cap(Toast.no_profile)]
