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

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import (DEBT, FOREVER, UNLIMITED, Credit, DatesSet, Extended, GraceState,
                                             KindLabel, Sub)
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB, PeriodCB
from awgbot.bot.handlers import home
from awgbot.bot.keyboards.profiles import extend as kb
from awgbot.bot.store import meta
from awgbot.proto.types import Moment
from awgbot.render.profiles import extend as words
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
DONE = Extended(end=Moment("2027-10-15T12:00:00+05:00"),
                credit=Credit(kind="month", before=2, after=4, cap=24, reason="credited"))


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


PROFILE = Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                  device_limit=3, created_at="2026-09-01T12:00:00+05:00")


async def _section(s, offered: list[str]) -> Any:
    """Подставной агент периода и продления; пояс показа — UTC+5."""
    s.agent.module("users", _narrow(users_api.Api, "get")).answer("get", PROFILE)
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "get", "extend_kinds", "kinds", "extend",
                                                  "dates_put"))
    sub.answer("get", SUB).answer("extend_kinds", offered).answer("kinds", KINDS).answer("extend", DONE)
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


def test_infinite_is_offered_to_a_new_profile_only_when_installed_and_never_to_an_extension():
    pairs = [(k.kind, k.label) for k in KINDS]
    assert _terms(kb.period_kb("create", 0, pairs)) == ["year", "day", "month", "week", "never"]
    assert "never" not in _terms(kb.period_kb("create", 0, [p for p in pairs if p[0] != "never"]))
    assert "never" not in _terms(kb.period_kb("extend", P, pairs, has_remainder=True, notify=True))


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
        await _press(s, dp, ClientCB(action="period_keep", client_id=P))
        await _press(s, dp, ClientCB(action="period_never", client_id=P))
        assert [(c["start"], c["end"], c["notify"]) for c in sub.calls_of("dates_put")] == [(START, None, False)]


async def test_a_period_button_without_the_dialog_or_of_another_profile_is_stale_and_writes_nothing(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="period_keep", client_id=P))
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, ClientCB(action="period_never", client_id=P + 1))
        assert sub.calls_of("dates_put") == []
        assert [(m.__api_method__, m.show_alert) for m in s.tg.sent] == [("answerCallbackQuery", True)]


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
        await _press(s, _dp(s), PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == [
            ("answerCallbackQuery", toast_cap(said), True)]
