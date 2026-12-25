"""Снятие паузы администратором: слово «снять» на карточке есть у приостановки со сроком и нет у приостановки «до
снятия» (стенд над собранной ролью); над подставным агентом — вопрос слоем над карточкой; паузы нет до вопроса — окно
«не на паузе» и свежая карточка без действия; отказ `not_paused` самого снятия — окно на свежей карточке, слой закрыт;
«уведомить» уходит аргументом из тумблера и снова включён на новом слое, действие одно — от администратора чата;
итог — всплывашкой на карточке, нового меню нет.

Цена ошибки: пауза снимается молча вопреки тумблеру или не тому профилю; старая кнопка при снятой паузе
показывает подтверждение и зовёт снятие ещё раз.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import NOT_PAUSED, GraceState, Pause, Resumed, Sub
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers import home
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.bot.handlers.admin.profiles import notify
from awgbot.proto.types import Moment
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.kit.tg import ok

UID, MID, P_ID = 7, 500, 3
ME = f"telegram:{UID}"
START = Moment("2026-09-15T12:00:00+05:00")
END = Moment("2027-09-15T12:00:00+05:00")
SUB = Sub(profile=P_ID, kind="year", start=START, end=END, end_shown=END, status="active", left_s=86400,
          warned=False, grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0,
          pause_used=0, can_pause=False, can_resume=False)
PAUSED = replace(SUB, pause=Pause(mode="user", since=START, reserved_days=7, until=None, frozen_s=0))
PROFILE = Profile(id=P_ID, name="A", kind="owner", service=False, admin=False, state="active", participant=P_ID,
                  device_limit=3, created_at="2026-09-01T12:00:00+05:00")


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


@pytest.fixture
def cards(monkeypatch) -> _card.Cards:
    return _card.install(monkeypatch)


async def _section(s, cards: _card.Cards, got: Sub = PAUSED) -> Any:
    """Подставной агент снятия паузы: само снятие; карточка — заглушкой с подпиской `got`."""
    cards.seen = replace(_card.SEEN, sub=got)
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "resume"))
    sub.answer("resume", Resumed(profile=P_ID, days=0, end=END))
    s.tg.on("editMessageText", ok(True))
    await s.db.run(nav.touch, Place(UID), MID)          # нажатое — живое меню: слой ложится на его место
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return sub


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главная администратора — заглушкой: карточка из подставного агента не собирается."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return "main", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, action: str) -> None:
    await dp.feed_update(s.bot, s.presses(UID, ClientCB(action=action, client_id=P_ID).pack(), mid=MID))


def _alerts(s) -> list[str]:
    return [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery" and m.show_alert]


async def test_the_lift_takes_notify_from_the_toggle_in_one_action_of_the_chat_admin(sockdir, cards):
    async with entry(sockdir) as s:
        sub = await _section(s, cards)
        dp = _dp(s)
        await _press(s, dp, "resume_pause")
        await _press(s, dp, "ntf_resume")
        await _press(s, dp, "resume_pause_yes")
        assert sub.calls_of("resume") == [{"profile": P_ID, "notify": False}]
        assert [a for op, a in s.agent.actors if op == "subscription.resume"] == [ME]
        assert len(s.agent.keys) == 1
        answers = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert answers[-1].text and not answers[-1].show_alert, "итог снятия — не всплывашкой"
        assert not [m for m in s.tg.sent if m.__api_method__.startswith("send")], "итог — новым меню"


async def test_the_toggle_is_back_on_when_the_confirmation_opens_again(sockdir, cards):
    async with entry(sockdir) as s:
        sub = await _section(s, cards)
        dp = _dp(s)
        await _press(s, dp, "resume_pause")
        await _press(s, dp, "ntf_resume")
        await _press(s, dp, "resume_pause")
        await _press(s, dp, "resume_pause_yes")
        assert [c["notify"] for c in sub.calls_of("resume")] == [True]


async def test_no_pause_before_the_question_is_the_window_on_a_fresh_card_and_no_action(sockdir, cards):
    async with entry(sockdir) as s:
        sub = await _section(s, cards, SUB)
        await _press(s, _dp(s), "resume_pause")
        assert _alerts(s) == [toast_cap(Toast.not_paused)]
        assert sub.calls_of("resume") == [] and cards.shown == [P_ID]
        assert _card.bodies(s) == [_card.TEXT], "вместо свежей карточки — вопрос"


async def test_a_refused_lift_not_paused_is_the_toast_and_the_dialog_is_closed(sockdir, cards):
    async with entry(sockdir) as s:
        sub = await _section(s, cards)
        sub.reset("resume").refuse("resume", "failed", {"why": NOT_PAUSED})
        dp = _dp(s)
        await _press(s, dp, "resume_pause")
        s.tg.sent.clear()
        await _press(s, dp, "resume_pause_yes")
        assert _alerts(s) == [toast_cap(Toast.not_paused)]
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        assert await ctx.get_data() == {}
        assert _card.bodies(s) == [_card.TEXT], "отказ не на свежей карточке"


@pytest.mark.parametrize("refusal", ["busy", "timeout"])
async def test_a_refused_lift_keeps_the_toggle_and_the_repeat_goes_with_it(sockdir, cards, refusal):
    """Отказ снятия оставляет подтверждение на месте — и тумблер в диалоге тем, что на экране."""
    async with entry(sockdir) as s:
        sub = await _section(s, cards)
        sub.reset("resume").refuse("resume", refusal, {}).answer("resume", Resumed(profile=P_ID, days=0, end=END))
        dp = _dp(s)
        await _press(s, dp, "resume_pause")
        await _press(s, dp, "ntf_resume")
        await _press(s, dp, "resume_pause_yes")
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        assert (await ctx.get_data()).get(notify.KEY) is False
        await _press(s, dp, "resume_pause_yes")
        assert [c["notify"] for c in sub.calls_of("resume")] == [False, False]
        assert await ctx.get_data() == {}


@pytest.mark.parametrize("days,offered", [(0, False), (7, True)])
async def test_the_card_offers_the_lift_of_an_admin_pause_only_with_a_term(days, offered, tmp_path, monkeypatch,
                                                                            sockdir):
    """Блок администратора с приостановкой «до снятия» снимается только разблокировкой — кнопки снятия паузы нет;
    со сроком — есть."""
    async def world(w) -> None:
        await WP.people(w)
        await P.block(w, WP.KS, "admin_silent", days)

    shot = Shot("adm.cl", "admin", (press(f"c:open:{WP.KS}"),), world, me=ADMIN, ready=(start(""),))
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    assert (f'data="c:resume_pause:{WP.KS}"' in block) is offered
