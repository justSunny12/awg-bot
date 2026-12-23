"""Кнопки экранов-диалогов раздела «Профили» действуют, только пока жив диалог, который их показал: двойной тап по
сроку продления, по «Снять паузу» и по пресету лимита — одно действие у агента, второе нажатие — ответ устаревшей
кнопки (кнопки прочь, главная новым сообщением); второе нажатие, пришедшее, пока первое ещё ждёт агента, — молча:
гаснет спиннер, меню не трогается — его перерисует первое;
выключенный тумблер «уведомить» не превращается в умолчание ни в одном вызове. Отказ агента оставляет диалог живым —
повтор проходит.

Цена ошибки: двойной тап продлевает профиль дважды и второй раз — с уведомлением вопреки выключенному тумблеру;
снимает паузу или пишет лимит повторно; второе нажатие шлёт главную рядом с экраном, который дорисует первое, — в
чате два живых меню; кнопка закрытого экрана действует по пустым данным.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Credit, Extended, GraceState, KindLabel, Pause, Resumed, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, LimitSet, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB, PeriodCB, PresetCB
from awgbot.bot.handlers import home
from awgbot.proto.types import Bytes, Moment
from awgbot.render import chat
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
START = Moment("2026-09-15T12:00:00+05:00")
END = Moment("2027-09-15T12:00:00+05:00")
PROFILE = Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                  device_limit=3, created_at="2026-09-01T12:00:00+05:00")
SUB = Sub(profile=P, kind="year", start=START, end=END, end_shown=END, status="active", left_s=86400, warned=False,
          grace=GraceState(used=False, debt_s=0, offer_days=0),
          pause=Pause(mode="user", since=START, reserved_days=7, until=None, frozen_s=0), pause_balance=0,
          pause_used=0, can_pause=False, can_resume=False)
ZERO = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=ZERO, period=ZERO, rf_month=ZERO,
              resets_at=Moment("2027-10-01T00:00:00+05:00"))
DONE = Extended(end=Moment("2027-10-15T12:00:00+05:00"),
                credit=Credit(kind="month", before=2, after=4, cap=24, reason="credited"))
LIFTED = Resumed(profile=P, days=0, end=END)

# (открыть экран, тумблер «уведомить», кнопка действия, модуль, операция)
FLOWS = {
    "extend": (ClientCB(action="extend", client_id=P), ClientCB(action="ntf_extend", client_id=P),
               PeriodCB(kind="month", ctx="extend", ref=P, keep=1), "subscription", "extend"),
    "resume": (ClientCB(action="resume_pause", client_id=P), ClientCB(action="ntf_resume", client_id=P),
               ClientCB(action="resume_pause_yes", client_id=P), "subscription", "resume"),
    "devs": (ClientCB(action="edit_limit", client_id=P), ClientCB(action="ntf_cli_devs", client_id=P),
             PresetCB(kind="cli_devs", ref=P, val=5), "users", "limit_put"),
    "traffic": (ClientCB(action="edit_traffic", client_id=P), ClientCB(action="ntf_cli_traffic", client_id=P),
                PresetCB(kind="cli_traffic", ref=P, val=100), "traffic", "limit_profile_put"),
}


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главная администратора — заглушкой: карточка из подставного агента не собирается."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return "main", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})


async def _section(s) -> dict[str, Any]:
    """Подставной агент продления, снятия паузы и лимитов; действия отвечают по договору."""
    users = s.agent.module("users", _narrow(users_api.Api, "get", "limit_put"))
    users.answer("get", PROFILE).answer_with("limit_put", lambda profile, device_limit, notify: replace(
        PROFILE, device_limit=device_limit))
    s.agent.module("devices", _narrow(devices_api.Api, "seats")).answer(
        "seats", Seat(profile=P, used=2, limit=3, free=True))
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "get", "extend_kinds", "kinds", "extend",
                                                  "resume"))
    sub.answer("get", SUB).answer("extend_kinds", ["month"]).answer("kinds", [KindLabel("month", "Месяц")])
    sub.answer("extend", DONE).answer("resume", LIFTED)
    traffic = s.agent.module("traffic", _narrow(traffic_api.Api, "month", "limit_profile_put"))
    traffic.answer("month", USAGE).answer("limit_profile_put", LimitSet(limit=Bytes(0), opened=False))
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return {"users": users, "subscription": sub, "traffic": traffic}


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, data: Any) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))


def _stale_said(s) -> bool:
    """Ответ устаревшей кнопки: всплывашка каркаса и главная новым сообщением."""
    said = [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
    return chat.STALE_MENU in said and [p.chat for p, _ in s.main] == [UID]


@pytest.mark.parametrize("flow", sorted(FLOWS))
async def test_a_double_tap_acts_once_and_the_second_press_is_a_stale_button(sockdir, flow):
    opener, toggle, act, module, op = FLOWS[flow]
    async with entry(sockdir) as s:
        fakes = await _section(s)
        dp = _dp(s)
        await _press(s, dp, opener)
        await _press(s, dp, toggle)
        await _press(s, dp, act)
        s.tg.sent.clear()
        await _press(s, dp, act)
        assert [c["notify"] for c in fakes[module].calls_of(op)] == [False]
        assert _stale_said(s)


@pytest.mark.parametrize("flow", sorted(FLOWS))
async def test_a_second_press_while_the_first_waits_for_the_agent_acts_nothing(sockdir, flow):
    opener, toggle, act, module, op = FLOWS[flow]
    async with entry(sockdir) as s:
        fakes = await _section(s)
        fake = fakes[module]
        dp = _dp(s)
        await _press(s, dp, opener)
        await _press(s, dp, toggle)
        entered, go = threading.Event(), threading.Event()
        answer = {"extend": DONE, "resume": LIFTED, "limit_put": PROFILE,
                  "limit_profile_put": LimitSet(limit=Bytes(0), opened=False)}[op]

        def held(**_: Any) -> Any:
            entered.set()
            go.wait(LIMIT_S)
            return answer
        fake.reset(op).answer_with(op, held)
        first = asyncio.ensure_future(_press(s, dp, act))
        try:
            await until(entered.is_set)
            s.tg.sent.clear()
            await _press(s, dp, act)
            assert [(m.__api_method__, m.text) for m in s.tg.sent] == [("answerCallbackQuery", None)]
        finally:
            go.set()
            await first
        assert s.main == [], "главная рядом с экраном первого нажатия — второе живое меню"
        assert [c["notify"] for c in fake.calls_of(op)] == [False]
        s.tg.sent.clear()
        await _press(s, dp, act)
        assert _stale_said(s), "первое кончилось — кнопка закрытого диалога снова отвечает как устаревшая"


@pytest.mark.parametrize("flow", sorted(FLOWS))
async def test_a_refused_action_keeps_the_dialog_and_the_repeat_goes_with_the_toggle(sockdir, flow):
    opener, toggle, act, module, op = FLOWS[flow]
    async with entry(sockdir) as s:
        fakes = await _section(s)
        fake = fakes[module]
        answer = {"extend": DONE, "resume": LIFTED, "limit_put": PROFILE,
                  "limit_profile_put": LimitSet(limit=Bytes(0), opened=False)}[op]
        fake.reset(op).refuse(op, "busy", {}).answer(op, answer)
        dp = _dp(s)
        await _press(s, dp, opener)
        await _press(s, dp, toggle)
        await _press(s, dp, act)
        await _press(s, dp, act)
        assert [c["notify"] for c in fake.calls_of(op)] == [False, False]
        assert s.main == []


@pytest.mark.parametrize("flow", sorted(FLOWS))
async def test_the_toggle_and_the_action_of_a_closed_screen_are_stale_and_act_nothing(sockdir, flow):
    """Экран открыт, затем открыт другой диалог (продление другого профиля гасит метку): кнопки первого — устарели."""
    opener, toggle, act, module, op = FLOWS[flow]
    async with entry(sockdir) as s:
        fakes = await _section(s)
        dp = _dp(s)
        await _press(s, dp, opener)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        await ctx.clear()
        for data in (toggle, act):
            s.tg.sent.clear()
            s.main.clear()
            await _press(s, dp, data)
            assert _stale_said(s)
        assert fakes[module].calls_of(op) == []
        assert s.agent.keys == []
