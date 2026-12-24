"""Ручная блокировка профиля над подставным агентом: вид и приостановка из данных кнопки уходят аргументами
`people.block`; снятие нескольких причин — одно `people.unblock` со всеми; одна ручная причина снимается сразу, без
выбора; несколько — выбор без действия. Каждый вызов — от администратора чата, одно действие на нажатие. Профиля
нет — одна всплывашка и ни одного действия; профиль пропал к действию — всплывашка раздела; иной отказ — входу.
Нажатие с целью «устройство» раздел профилей не берёт.

Цена ошибки: владелец узнаёт о тихой блокировке, профиль закрыт без приостановки, «снять все» снимает по одной
причине за действие (половина снята при отказе посередине), блокировка устройства уходит в профиль.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Blocked, Closure
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import GraceState, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, routers
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import block, card
from awgbot.proto.types import Moment
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
ME = f"telegram:{UID}"
GONE = {"why": NO_PROFILE}
BOTH = ["admin_silent", "admin_notified"]


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


PROFILE = Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                  device_limit=3, created_at="2026-09-01T12:00:00+05:00")


def _sub(end: str | None) -> Sub:
    return Sub(profile=P, kind="year", start=Moment("2026-09-15T12:00:00+05:00"),
               end=None if end is None else Moment(end), end_shown=None if end is None else Moment(end),
               status="active", left_s=86400, warned=False, grace=GraceState(used=False, debt_s=0, offer_days=0),
               pause=None, pause_balance=0, pause_used=0, can_pause=False, can_resume=False)


MARKUP = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="c", callback_data="x:c")]])


@pytest.fixture
def cards(monkeypatch) -> list[int]:
    """Карточка — заглушкой (её слова проверяют эталоны): номера профилей, чью карточку собирали."""
    shown: list[int] = []

    async def parts(link: Any, clock: Any, p: Profile) -> tuple[str, InlineKeyboardMarkup]:
        shown.append(int(p.id))
        return "card", MARKUP
    monkeypatch.setattr(card, "parts", parts)
    return shown


@pytest.fixture
def mains(monkeypatch) -> list[int]:
    shown: list[int] = []

    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        shown.append(ctx["place"].chat)
        return "main", MARKUP
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return shown


async def _section(s, reasons: list[str], *, end: str | None = "2027-09-15T12:00:00+05:00") -> tuple[Any, Any]:
    users = s.agent.module("users", _narrow(users_api.Api, "get"))
    users.answer("get", PROFILE)
    s.agent.module("subscription", _narrow(subscription_api.Api, "get")).answer("get", _sub(end))
    s.agent.module("blocks", _narrow(blocks_api.Api, "profile")).answer(
        "profile", Closure(reasons=list(reasons), shown=[r for r in reasons if r != "admin_silent"]))
    people = s.agent.module("people", _narrow(people_api.Api, "block", "unblock"))
    people.answer("block", Blocked(reasons=["admin_notified"], changed=True)).answer(
        "unblock", Blocked(reasons=[], changed=True))
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return users, people


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


# кнопка действия — из открытого экрана: блокировки или выбора причины
OPENS = {"block": block.BLOCK, "unblock": block.UNBLOCK}


async def _press(s, dp, action: str, kind: str = "", days: int = -1, target: str = "cli") -> None:
    data = BlockCB(target=target, action=action, ref=P, kind=kind, days=days).pack()
    if target == "cli" and action in OPENS:
        await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), OPENS[action], P)
    await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))


def _acts(s) -> list[tuple[str, str | None]]:
    return [(op, a) for op, a in s.agent.actors if op.startswith("people.")]


@pytest.mark.parametrize("kind,days,reason,pause", [("notified", 0, "admin_notified", 0),
                                                    ("silent", -1, "admin_silent", None),
                                                    ("notified", 30, "admin_notified", 30)])
async def test_the_kind_and_the_pause_of_the_button_go_as_the_arguments(sockdir, cards, kind, days, reason, pause):
    async with entry(sockdir) as s:
        _, people = await _section(s, [])
        await _press(s, _dp(s), "block", kind, days)
        assert [(c["profile"], c["reason"], c["pause"]) for c in people.calls_of("block")] == [(P, reason, pause)]
        assert _acts(s) == [("people.block", ME)] and len(s.agent.keys) == 1
        assert cards == [P]
        answer = s.tg.sent[-1]
        assert answer.__api_method__ == "answerCallbackQuery" and answer.text and not answer.show_alert


async def test_removing_all_reasons_is_one_unblock_with_all_of_them(sockdir, cards):
    async with entry(sockdir) as s:
        _, people = await _section(s, BOTH)
        await _press(s, _dp(s), "unblock", "all")
        assert [(c["profile"], sorted(c["reasons"])) for c in people.calls_of("unblock")] == [(P, sorted(BOTH))]
        assert _acts(s) == [("people.unblock", ME)] and cards == [P]


async def test_a_named_reason_is_the_only_one_removed(sockdir, cards):
    async with entry(sockdir) as s:
        _, people = await _section(s, BOTH)
        await _press(s, _dp(s), "unblock", "notified")
        assert [c["reasons"] for c in people.calls_of("unblock")] == [["admin_notified"]]


@pytest.mark.parametrize("reasons,removed", [(["admin_silent", "paused"], ["admin_silent"]),
                                             (["expiry"], BOTH)])
async def test_one_manual_reason_or_none_is_removed_at_once(sockdir, cards, reasons, removed):
    async with entry(sockdir) as s:
        _, people = await _section(s, reasons)
        await _press(s, _dp(s), "menu_unblock")
        assert [c["reasons"] for c in people.calls_of("unblock")] == [removed]
        assert cards == [P]


async def test_several_manual_reasons_are_a_choice_without_an_action(sockdir, cards):
    async with entry(sockdir) as s:
        _, people = await _section(s, BOTH)
        await _press(s, _dp(s), "menu_unblock")
        assert people.calls_of("unblock") == [] and cards == []
        assert s.tg.names()[:1] == ["editMessageText"]


@pytest.mark.parametrize("end,rows", [("2027-09-15T12:00:00+05:00", 3), (None, 2)])
async def test_the_pause_toggle_is_there_only_with_an_end_and_opening_is_no_action(sockdir, cards, end, rows):
    async with entry(sockdir) as s:
        await _section(s, [], end=end)
        await _press(s, _dp(s), "menu_block")
        edit = next(m for m in s.tg.sent if m.__api_method__ == "editMessageText")
        assert len(edit.reply_markup.inline_keyboard) == rows
        assert _acts(s) == [] and s.agent.keys == []


@pytest.mark.parametrize("action,kind", [("menu_block", ""), ("block", "notified"), ("menu_unblock", ""),
                                         ("unblock", "all"), ("cancel", "")])
async def test_a_press_on_a_gone_profile_is_one_toast_and_no_action(sockdir, cards, action, kind):
    async with entry(sockdir) as s:
        users, _ = await _section(s, BOTH)
        users.reset("get").refuse("get", "failed", GONE)
        await _press(s, _dp(s), action, kind)
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"]
        assert s.tg.sent[0].show_alert and s.tg.sent[0].text
        assert _acts(s) == [] and cards == []


async def test_a_profile_gone_by_the_action_is_the_toast_of_the_section(sockdir, cards):
    async with entry(sockdir) as s:
        _, people = await _section(s, [])
        people.reset("block").refuse("block", "failed", GONE)
        await _press(s, _dp(s), "block", "notified", 0)
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"]
        assert s.tg.sent[0].show_alert and cards == []


async def test_the_device_target_is_not_taken_by_the_profiles(sockdir, cards, mains):
    async with entry(sockdir) as s:
        await _section(s, BOTH)
        for action, kind in (("menu_block", ""), ("block", "silent"), ("menu_unblock", ""), ("unblock", "all"),
                             ("cancel", "")):
            await _press(s, _dp(s), action, kind, target="dev")
        mine = {"users", "people", "blocks", "subscription"}
        assert [op for op, _ in s.agent.actors if op.split(".")[0] in mine] == [] and cards == []


@pytest.mark.parametrize("menu,action,kind", [("menu_block", "block", "notified"), ("menu_unblock", "unblock", "all")])
async def test_the_cancelled_screen_no_longer_acts(sockdir, cards, mains, menu, action, kind):
    async with entry(sockdir) as s:
        await _section(s, BOTH)
        dp = _dp(s)
        await _press(s, dp, menu)
        await _press(s, dp, "cancel")
        old = BlockCB(target="cli", action=action, ref=P, kind=kind).pack()
        await dp.feed_update(s.bot, s.presses(UID, old, mid=MID))
        assert cards and _acts(s) == []
