"""Ручная блокировка профиля над подставным агентом, слоями над карточкой: вид и приостановка из данных кнопки уходят
аргументами `people.block`; снятие нескольких причин — одно `people.unblock` со всеми; одна ручная причина (или ни одной)
снимается сразу, без выбора; две — выбор слоем без действия; сняли одну из двух — свои слова (профиль остаётся закрытым),
сняли все — «разблокирован». Итог — всплывашкой на свежей карточке, нового меню нет. Каждый вызов — от администратора
чата, одно действие на нажатие. Профиля нет — одна всплывашка и ни одного действия; профиль пропал к действию —
всплывашка раздела, слой жив; иной отказ — входу. Нажатие с целью «устройство» раздел профилей не берёт.

Цена ошибки: владелец узнаёт о тихой блокировке, профиль закрыт без приостановки, «снять все» снимает по одной
причине за действие (половина снята при отказе посередине), администратор после снятия одной причины думает, что
профиль открыт, блокировка устройства уходит в профиль.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.blocks.model import Blocked, Closure
from awgbot.agent.people import api as people_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, routers
from awgbot.bot.callbacks import BlockCB, CancelCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import block
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.render import blocks as words
from awgbot.render.textfmt.atoms import toast
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.kit.tg import ok

UID, MID, P = 7, 500, _card.P
ME = f"telegram:{UID}"
GONE = {"why": NO_PROFILE}
BOTH = ["admin_silent", "admin_notified"]
NAME = _card.PROFILE.name


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


MARKUP = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="c", callback_data="x:c")]])


@pytest.fixture
def cards(monkeypatch) -> _card.Cards:
    return _card.install(monkeypatch)


@pytest.fixture
def mains(monkeypatch) -> list[int]:
    shown: list[int] = []

    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        shown.append(ctx["place"].chat)
        return "main", MARKUP
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return shown


async def _section(s, cards: _card.Cards, reasons: list[str], *, end: Any = _card.END) -> Any:
    cards.seen = replace(cards.seen, closure=Closure(reasons=list(reasons), shown=[r for r in reasons if r != "admin_silent"]),
                         sub=_card.sub_of(end=end, end_shown=end))
    people = s.agent.module("people", _narrow(people_api.Api, "block", "unblock"))
    people.answer("block", Blocked(reasons=["admin_notified"], changed=True)).answer(
        "unblock", Blocked(reasons=[], changed=True))
    s.tg.on("editMessageText", ok(True))
    await s.db.run(nav.touch, Place(UID), MID)          # нажатое — живое меню: слой ложится на его место
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return people


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


# кнопка действия — из открытого слоя: блокировки или выбора причины
OPENS = {"block": block.BLOCK, "unblock": block.UNBLOCK}


async def _press(s, dp, action: str, kind: str = "", days: int = -1, target: str = "cli", *, opened: bool = True) -> None:
    data = BlockCB(target=target, action=action, ref=P, kind=kind, days=days).pack()
    if opened and target == "cli" and action in OPENS:
        await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), OPENS[action], P)
    await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))


def _acts(s) -> list[tuple[str, str | None]]:
    return [(op, a) for op, a in s.agent.actors if op.startswith("people.")]


def _answers(s) -> list[tuple[Any, Any]]:
    return [(m.text, bool(m.show_alert)) for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]


@pytest.mark.parametrize("kind,days,reason,pause", [("notified", 0, "admin_notified", 0),
                                                    ("silent", -1, "admin_silent", None),
                                                    ("notified", 30, "admin_notified", 30)])
async def test_the_kind_and_the_pause_of_the_button_go_as_the_arguments(sockdir, cards, kind, days, reason, pause):
    async with entry(sockdir) as s:
        people = await _section(s, cards, [])
        dp = _dp(s)
        await _press(s, dp, "menu_block")
        s.tg.sent.clear()
        await _press(s, dp, "block", kind, days, opened=False)
        assert [(c["profile"], c["reason"], c["pause"]) for c in people.calls_of("block")] == [(P, reason, pause)]
        assert _acts(s) == [("people.block", ME)] and len(s.agent.keys) == 1
        assert cards.shown == [P, P], "итог — не на свежей карточке"
        said = toast(words.profile_blocked(NAME, silent=kind == "silent"))
        assert _answers(s) == [(said, False)]
        assert [m.__api_method__ for m in s.tg.sent if m.__api_method__.startswith("send")] == [], "новое меню ниже"


async def test_removing_all_reasons_is_one_unblock_with_all_of_them_and_says_unblocked(sockdir, cards):
    async with entry(sockdir) as s:
        people = await _section(s, cards, BOTH)
        dp = _dp(s)
        await _press(s, dp, "menu_unblock")
        s.tg.sent.clear()
        await _press(s, dp, "unblock", "all", opened=False)
        assert [(c["profile"], sorted(c["reasons"])) for c in people.calls_of("unblock")] == [(P, sorted(BOTH))]
        assert _acts(s) == [("people.unblock", ME)]
        assert _answers(s) == [(toast(words.profile_unblocked(NAME)), False)]


@pytest.mark.parametrize("kind,reason", [("notified", "admin_notified"), ("silent", "admin_silent")])
async def test_one_of_two_reasons_lifted_is_only_it_and_says_the_profile_stays_closed(sockdir, cards, kind, reason):
    """Сняли одну из двух — профиль остаётся закрытым: слова снятой причины, а не «разблокирован»."""
    async with entry(sockdir) as s:
        people = await _section(s, cards, BOTH)
        dp = _dp(s)
        await _press(s, dp, "menu_unblock")
        s.tg.sent.clear()
        await _press(s, dp, "unblock", kind, opened=False)
        assert [c["reasons"] for c in people.calls_of("unblock")] == [[reason]]
        assert _answers(s) == [(toast(words.one_lifted(reason)), False)]
        assert words.one_lifted(reason) != words.profile_unblocked(NAME)


@pytest.mark.parametrize("reasons,removed", [(["admin_silent", "paused"], ["admin_silent"]),
                                             (["expiry"], BOTH)])
async def test_one_manual_reason_or_none_is_removed_at_once(sockdir, cards, reasons, removed):
    async with entry(sockdir) as s:
        people = await _section(s, cards, reasons)
        await _press(s, _dp(s), "menu_unblock")
        assert [sorted(c["reasons"]) for c in people.calls_of("unblock")] == [sorted(removed)]
        assert cards.shown == [P]
        assert _answers(s) == [(toast(words.profile_unblocked(NAME)), False)]


async def test_several_manual_reasons_are_a_choice_layer_without_an_action(sockdir, cards):
    async with entry(sockdir) as s:
        people = await _section(s, cards, BOTH)
        await _press(s, _dp(s), "menu_unblock")
        assert people.calls_of("unblock") == [] and s.agent.keys == []
        (layer,) = _card.bodies(s)
        assert layer.startswith(_card.TEXT), "выбор — не слоем над карточкой"
        offered = [BlockCB(target="cli", action="unblock", ref=P, kind=k).pack() for k in ("silent", "notified", "all")]
        assert set(offered) <= set(_card.datas(layer)), _card.datas(layer)
        assert CancelCB(kind=CARD, ref=P).pack() in _card.datas(layer)


@pytest.mark.parametrize("end,toggles", [(_card.END, 2), (None, 1)])
async def test_the_pause_toggle_is_there_only_with_an_end_and_opening_is_no_action(sockdir, cards, end, toggles):
    async with entry(sockdir) as s:
        await _section(s, cards, [], end=end)
        await _press(s, _dp(s), "menu_block")
        (layer,) = _card.bodies(s)
        menus = [d for d in _card.datas(layer) if d.startswith(f"bl:cli:menu_block:{P}:")]
        assert len(menus) == toggles, menus
        assert _acts(s) == [] and s.agent.keys == []


@pytest.mark.parametrize("action", ["menu_block", "menu_unblock"])
async def test_a_question_on_a_gone_profile_is_one_toast_and_no_action(sockdir, cards, action):
    async with entry(sockdir) as s:
        await _section(s, cards, BOTH)
        cards.always = _card.GONE
        await _press(s, _dp(s), action)
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"]
        assert s.tg.sent[0].show_alert and s.tg.sent[0].text
        assert _acts(s) == [] and cards.shown == []


@pytest.mark.parametrize("action,kind", [("block", "notified"), ("unblock", "all")])
async def test_a_profile_gone_by_the_action_is_the_toast_of_the_section_and_the_layer_stays(sockdir, cards, action, kind):
    async with entry(sockdir) as s:
        people = await _section(s, cards, BOTH)
        people.reset(action).refuse(action, "failed", GONE)
        dp = _dp(s)
        await _press(s, dp, action, kind, 0)
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"]
        assert s.tg.sent[0].show_alert and cards.shown == []
        data = await dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID).get_data()
        assert data.get(dialog.KEY) == f"{OPENS[action]}:{P}", "отказ действия закрыл слой"


async def test_the_device_target_is_not_taken_by_the_profiles(sockdir, cards, mains):
    async with entry(sockdir) as s:
        await _section(s, cards, BOTH)
        for action, kind in (("menu_block", ""), ("block", "silent"), ("menu_unblock", ""), ("unblock", "all")):
            await _press(s, _dp(s), action, kind, target="dev")
        assert [op for op, _ in s.agent.actors if op.startswith("people.")] == []
        assert cards.read == [] and cards.shown == []


@pytest.mark.parametrize("menu,action,kind", [("menu_block", "block", "notified"), ("menu_unblock", "unblock", "all")])
async def test_the_cancelled_layer_no_longer_acts(sockdir, cards, mains, menu, action, kind):
    async with entry(sockdir) as s:
        await _section(s, cards, BOTH)
        dp = _dp(s)
        await _press(s, dp, menu)
        await dp.feed_update(s.bot, s.presses(UID, CancelCB(kind=CARD, ref=P).pack(), mid=MID))
        old = BlockCB(target="cli", action=action, ref=P, kind=kind).pack()
        await dp.feed_update(s.bot, s.presses(UID, old, mid=MID))
        assert cards.shown and _acts(s) == []
