"""Период и продление над подставным агентом: сроки на кнопках — ровно те, что даёт `subscription.extend_kinds`,
в порядке установки (`subscription.kinds`); «∞» у продления нет, у нового профиля — только если «бессрочно» среди
видов установки; даты уходят моментом пояса показа; остаток — из кнопки, «уведомить» — из тумблера; отказы
продления `debt`, `unlimited`, `forever` — слова таблицы раздела всплывашкой; кнопки периода без открытого диалога
или от другого профиля — «кнопка устарела» без записи. Каждое действие — от администратора чата, ключ на нажатие.

Цена ошибки: администратор продлевает сроком короче долга отсрочки или бессрочную; дата, введённая по местному
времени, записывается со сдвигом пояса; продление сжигает остаток вопреки тумблеру; старая кнопка меняет период не
того профиля.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import (DEBT, FOREVER, KIND, UNLIMITED, Credit, DatesSet, Extended, GraceState,
                                             KindLabel, Pause, Sub)
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB, Menu, PeriodCB
from awgbot.bot.handlers.admin.profiles import notify
from awgbot.bot.handlers import home
from awgbot.bot.keyboards.profiles import create as create_kb
from awgbot.bot.keyboards.profiles import extend as kb
from awgbot.bot.states import EditPeriod
from awgbot.bot.store import meta
from awgbot.proto.types import Bytes, Moment
from awgbot.render import chat
from awgbot.render.clock import Clock
from awgbot.render.profiles import edit as edit_words
from awgbot.render.profiles import extend as words
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
ME = f"telegram:{UID}"
YEKT = timezone(timedelta(hours=5))
START = Moment("2026-09-15T12:00:00+05:00")
END = Moment("2027-09-15T12:00:00+05:00")
KINDS = [KindLabel("year", ""), KindLabel("day", ""), KindLabel("month", "Месяц"), KindLabel("never", ""),
         KindLabel("week", "")]
SUB = Sub(profile=P, kind="year", start=START, end=END, end_shown=END, status="active", left_s=86400, warned=False,
          grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0, pause_used=0,
          can_pause=False, can_resume=False)
# заблокирован с открытой приостановкой: записанного конца нет, настоящий — отложен
PAUSED = replace(SUB, end=None, pause=Pause(mode="admin_open", since=START, reserved_days=0, until=None, frozen_s=0))
ZERO = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=ZERO, period=ZERO, rf_month=ZERO,
              resets_at=Moment("2027-10-01T00:00:00+05:00"))
DONE = Extended(end=Moment("2027-10-15T12:00:00+05:00"),
                credit=Credit(kind="month", before=2, after=4, cap=24, reason="credited"))


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


PROFILE = Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                  device_limit=3, created_at="2026-09-01T12:00:00+05:00")


async def _section(s, offered: list[str], got: Sub = SUB) -> Any:
    """Подставной агент периода и продления; пояс показа — UTC+5."""
    s.agent.module("users", _narrow(users_api.Api, "get")).answer("get", PROFILE)
    s.agent.module("traffic", _narrow(traffic_api.Api, "month")).answer("month", USAGE)
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "get", "extend_kinds", "kinds", "extend",
                                                  "dates_put"))
    sub.answer("get", got).answer("extend_kinds", offered).answer("kinds", KINDS).answer("extend", DONE)
    sub.answer_with("dates_put", lambda profile, start, end, notify: DatesSet(start=start, end=end, status="active"))
    s.tg.on("editMessageText", ok(True))
    await s.db.run(meta.set_zone, "Asia/Yekaterinburg")
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return sub


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главная администратора — заглушкой: после продления карточка из подставного агента не собирается."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return "main", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, data: Any) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))


def _terms(markup: InlineKeyboardMarkup) -> list[str]:
    """Виды сроков на кнопках по порядку (без тумблера остатка)."""
    out = []
    for row in markup.inline_keyboard:
        for b in row:
            if b.callback_data and b.callback_data.startswith("p:"):
                kind = PeriodCB.unpack(b.callback_data).kind
                if kind != "keep_tgl":
                    out.append(kind)
    return out


async def test_the_terms_are_what_the_agent_offers_in_the_install_order(sockdir):
    async with entry(sockdir) as s:
        await _section(s, ["month", "year", "day"])
        await _press(s, _dp(s), ClientCB(action="extend", client_id=P))
        shown = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert _terms(shown[-1].reply_markup) == ["year", "day", "month"]


def _labels(markup: InlineKeyboardMarkup) -> dict[str, str]:
    return {PeriodCB.unpack(b.callback_data).kind: b.text for row in markup.inline_keyboard for b in row
            if b.callback_data and b.callback_data.startswith("p:") and PeriodCB.unpack(b.callback_data).kind != "keep_tgl"}


def test_a_kind_has_one_label_on_the_wizard_and_the_extension_and_infinite_is_the_wizard_s_only():
    pairs = [(k.kind, k.label) for k in KINDS]
    wizard = create_kb.period_kb(pairs)
    assert _terms(wizard) == ["year", "day", "month", "week", "never"]
    assert "never" not in _terms(create_kb.period_kb([p for p in pairs if p[0] != "never"]))
    for back in (ClientCB(action="open", client_id=P), Menu(action="expiring")):
        extension = kb.extend_kb(P, pairs, keep=True, has_remainder=True, back=back, notify=True)
        assert _labels(extension) == {k: v for k, v in _labels(wizard).items() if k != "never"}
        assert [b.callback_data for b in extension.inline_keyboard[-1]] == [back.pack()]


async def test_dates_go_as_moments_of_the_display_zone(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await dp.feed_update(s.bot, s.says(UID, "01.09.2027 08:30"))
        await dp.feed_update(s.bot, s.says(UID, "15.10.2027"))
        (call,) = sub.calls_of("dates_put")
        assert datetime.fromisoformat(call["start"]) == datetime(2027, 9, 1, 8, 30, tzinfo=YEKT)
        assert datetime.fromisoformat(call["end"]) == datetime(2027, 10, 15, tzinfo=YEKT)
        assert call["notify"] is True
        assert [a for op, a in s.agent.actors if op == "subscription.dates_put"] == [ME]


async def test_keep_and_infinite_buttons_write_the_current_start_and_no_end_with_the_toggle(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await _press(s, dp, ClientCB(action="ntf_period", client_id=P))
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        await _press(s, dp, ClientCB(action="period_never_end", client_id=P))
        assert [(c["start"], c["end"], c["notify"]) for c in sub.calls_of("dates_put")] == [(START, None, False)]


async def test_a_period_button_without_the_dialog_or_of_another_profile_is_stale_and_writes_nothing(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, ClientCB(action="period_never_end", client_id=P + 1))
        assert sub.calls_of("dates_put") == []
        # ответ устаревшей кнопки каркаса: всплывашка и главная новым сообщением — на оба нажатия
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [chat.STALE_MENU]
        assert [p.chat for p, _ in s.main] == [UID, UID]


async def test_the_extension_takes_the_remainder_from_the_button_and_notify_from_the_toggle(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        await _press(s, dp, ClientCB(action="ntf_extend", client_id=P))
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=0))
        assert sub.calls_of("extend") == [{"profile": P, "kind": "month", "keep_remainder": False, "notify": False}]
        assert [a for op, a in s.agent.actors if op == "subscription.extend"] == [ME]
        assert len(s.agent.keys) == 1


@pytest.mark.parametrize("code,said", [(DEBT, Toast.stale), (UNLIMITED, words.EXTEND_FOREVER_TOAST),
                                       (FOREVER, Toast.stale)])
async def test_a_refused_extension_is_the_words_of_the_section(sockdir, code, said):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        sub.reset("extend").refuse("extend", "failed", {"why": code})
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        # подписка изменилась, пока экран висел (долг отсрочки, бессрочная) — после всплывашки свежий экран
        fresh = [("editMessageText", None)] if code in (DEBT, UNLIMITED) else []
        assert [(m.__api_method__, m.text if m.__api_method__ == "answerCallbackQuery" else None)
                for m in s.tg.sent] == [("answerCallbackQuery", toast_cap(said)), *fresh]
        assert s.tg.sent[0].show_alert


@pytest.mark.parametrize("how", ["button", "text"])
async def test_keep_at_the_end_of_a_paused_profile_writes_the_deferred_end_and_the_edit_screen_shows_it(sockdir, how):
    async with entry(sockdir) as s:
        sub = await _section(s, [], PAUSED)
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        if how == "button":
            await _press(s, dp, ClientCB(action="period_keep_end", client_id=P))
        else:
            await dp.feed_update(s.bot, s.says(UID, "-"))
        assert [c["end"] for c in sub.calls_of("dates_put")] == [END]
        shown = edit_words.edit_text(Clock(YEKT, datetime.now(YEKT)), "A", start=START, end=END, device_limit=3,
                                     traffic_limit=0)
        assert any(shown in (m.text or "") for m in s.tg.sent if m.__api_method__ == "sendMessage")


async def test_an_unknown_kind_of_the_extension_is_the_section_s_toast_and_another_code_goes_to_the_entry(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        sub.reset("extend").refuse("extend", "failed", {"why": KIND}).refuse("extend", "failed", {"why": "other"})
        dp = _dp(s)
        mine = toast_cap(kinds_words.unknown("month"))
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == [("answerCallbackQuery", mine, True)]
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"] and s.tg.sent[0].text != mine


async def test_the_extend_view_over_a_dirty_dialog_sets_the_defaults_of_the_screen(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        await ctx.set_state(EditPeriod.end)
        await ctx.set_data({"client_id": P, notify.KEY: False, "keep": False})
        await dp.feed_update(s.bot, s.says(UID, f"/start extend-{P}"))
        assert await ctx.get_state() is None
        assert {k: (await ctx.get_data()).get(k) for k in (notify.KEY, "keep", "client_id")} == {
            notify.KEY: True, "keep": True, "client_id": None}
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [c["notify"] for c in sub.calls_of("extend")] == [True]


async def test_extend_from_the_card_over_an_open_input_closes_it_and_sets_the_defaults(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        await ctx.set_state(EditPeriod.end)
        await ctx.set_data({"client_id": P, notify.KEY: False, "keep": False})
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        assert await ctx.get_state() is None
        assert {k: (await ctx.get_data()).get(k) for k in (notify.KEY, "keep", "client_id")} == {
            notify.KEY: True, "keep": True, "client_id": None}
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [c["notify"] for c in sub.calls_of("extend")] == [True]
