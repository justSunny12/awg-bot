"""Дверь — слово в тексте (`bot/handlers/door.py`) в диспетчере роли сервера: `go:<параметр>` ведёт туда же, куда
`/start <параметр>`; в живом меню — на его месте, из прочего сообщения — новым меню внизу.

Цена ошибки: дверь уведомления перерисовывает уведомление — оно пропало; дверь в меню шлёт второе меню; шаг пути над
вводом оставляет диалог открытым — следующий текст человека уходит вводом; приглашение осталось служебным — уборка
сносит меню; двойное касание даёт два живых меню.
"""
from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import lists, routers, screens
from awgbot.bot.callbacks import GoCB
from awgbot.bot.handlers import home
from awgbot.bot.lists import snapshot
from awgbot.bot.middleware import ADMIN, CLIENT
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render import chat, links
from awgbot.render.panel import admin as words
from awgbot.render.textfmt import rich
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import WHEN, entry, who
from tests5.kit.tg import ok

UID, MID, OLD = 7, 500, 400
CARD = links.param(links.CL, 5)
GONE = links.param(links.CL, 6)


def _kb(name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=name, callback_data=f"x:{name}")]])


@pytest.fixture
def seen(monkeypatch) -> list[tuple[str, int]]:
    """Карточка профиля 5 есть, прочих нет; главная — у администратора и пользователя."""
    calls: list[tuple[str, int]] = []

    async def card(ref: int, **ctx: Any) -> screens.Parts | None:
        calls.append(("card", ref))
        assert ctx["place"] == Place(UID)
        return ("card", _kb("card")) if ref == 5 else None

    async def main(**ctx: Any) -> screens.Parts:
        calls.append(("main", 0))
        assert ctx["place"] == Place(UID)
        return "main", _kb("main")

    async def measure(link: Any) -> None:
        calls.append(("measure", 0))
    monkeypatch.setitem(screens._BUILDERS, ("cl", ADMIN), card)
    monkeypatch.setattr(home, "MAINS", {ADMIN: main, CLIENT: main})
    monkeypatch.setattr(home, "_REFRESH", {ADMIN: measure})
    return calls


def _dp(s):
    s.tg.on("editMessageText", ok(True)).on("deleteMessages", ok(True))
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, gate=s.gate)


async def _live(s, mid: int = MID) -> None:
    await s.db.run(nav.touch, Place(UID), mid)


def _go(s, to: str, mid: int = MID):
    return s.presses(UID, GoCB(to=to).pack(), mid=mid)


def _shown(s) -> list[tuple[str, int | None, str]]:
    return [(m.__api_method__, getattr(m, "message_id", None), m.text) for m in s.tg.sent
            if m.__api_method__ in ("sendMessage", "editMessageText")]


def _toasts(s) -> list[str | None]:
    return [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]


@pytest.mark.parametrize("to", [CARD, links.UPD, links.build("snap", key="a" * 10)])
def test_the_button_data_are_the_ones_the_text_carries(to):
    assert f'data="{GoCB(to=to).pack()}"' in rich.go(to, "a")


async def test_a_door_in_the_live_menu_opens_the_screen_in_its_place(sockdir, seen):
    async with entry(sockdir) as s:
        await _live(s)
        await _dp(s).feed_update(s.bot, _go(s, CARD))
        assert seen == [("card", 5)] and _shown(s) == [("editMessageText", MID, "card")] and _toasts(s) == [None]
        assert await s.db.run(nav.live, Place(UID)) == MID


async def test_a_door_over_an_input_ends_it_and_the_prompt_is_a_menu_again(sockdir, seen):
    async with entry(sockdir) as s:
        dp = _dp(s)
        state = FSMContext(dp.storage, StorageKey(bot_id=s.bot.id, chat_id=UID, user_id=UID))
        await state.set_state("EditName:value")
        await state.update_data(ctx_kind="cl")
        await _live(s)
        for mid in (MID, MID + 1):                               # приглашение на месте меню и ввод человека
            await s.db.run(content.add, Place(UID), mid)
        await dp.feed_update(s.bot, _go(s, CARD))
        assert await state.get_state() is None and await state.get_data() == {}
        assert [m.message_ids for m in s.tg.sent if m.__api_method__ == "deleteMessages"] == [[MID + 1]]
        assert "deleteMessage" not in s.tg.names()               # само меню на месте
        assert await s.db.run(content.pop, Place(UID)) == []
        assert _shown(s) == [("editMessageText", MID, "card")]


async def test_a_door_in_a_notification_opens_a_new_menu_and_leaves_it_alone(sockdir, seen):
    async with entry(sockdir) as s:
        await _live(s, OLD)
        await _dp(s).feed_update(s.bot, _go(s, CARD))
        assert _shown(s) == [("sendMessage", None, "card")]
        assert MID not in [getattr(m, "message_id", None) for m in s.tg.sent]
        assert await s.db.run(nav.live, Place(UID)) not in (OLD, MID, None)


async def test_the_second_touch_of_a_notification_door_is_silent_while_the_first_opens(sockdir, seen, monkeypatch):
    came, let = asyncio.Event(), asyncio.Event()

    async def slow(ref: int, **ctx: Any) -> screens.Parts:
        came.set()
        await let.wait()
        return "card", _kb("card")
    monkeypatch.setitem(screens._BUILDERS, ("cl", ADMIN), slow)
    async with entry(sockdir) as s:
        dp = _dp(s)
        first = asyncio.ensure_future(dp.feed_update(s.bot, _go(s, CARD)))
        await came.wait()
        async with asyncio.timeout(5):                           # не молчит — ждёт первое вечно
            await dp.feed_update(s.bot, _go(s, CARD))
        assert _shown(s) == [] and _toasts(s) == [None]
        let.set()
        await first
        assert _shown(s) == [("sendMessage", None, "card")]


@pytest.mark.parametrize("live, way", [(True, "editMessageText"), (False, "sendMessage")])
async def test_a_door_to_what_is_gone_says_so_and_shows_the_main_there(sockdir, seen, live, way):
    async with entry(sockdir) as s:
        if live:
            await _live(s)
        await _dp(s).feed_update(s.bot, _go(s, GONE))
        assert seen == [("card", 6), ("main", 0)] and _toasts(s) == [chat.STALE_MENU]
        assert [(n, t) for n, _, t in _shown(s)] == [(way, "main")]


async def test_refresh_measures_and_redraws_the_main(sockdir, seen):
    async with entry(sockdir) as s:
        await _live(s)
        await _dp(s).feed_update(s.bot, _go(s, links.REFRESH))
        assert seen == [("measure", 0), ("main", 0)] and _toasts(s) == [words.REFRESHING]
        assert _shown(s) == [("editMessageText", MID, "main")]


@pytest.mark.parametrize("to", [links.REFRESH, CARD, links.build("nokind"), "zz-5"])
async def test_a_door_the_role_does_not_have_is_a_stale_button(sockdir, seen, to):
    async with entry(sockdir, who(UID, "user")) as s:
        await _live(s)
        await _dp(s).feed_update(s.bot, _go(s, to))
        assert seen == [("main", 0)] and _toasts(s) == [chat.STALE_MENU]
        assert _shown(s) == [("sendMessage", None, "main")]


@pytest.mark.parametrize("live", [True, False])
async def test_a_door_to_a_kept_list_opens_it(sockdir, seen, live, monkeypatch):
    news: list[bool] = []
    real = lists.first_page

    async def spy(*a: Any, new: bool, **kw: Any) -> screens.Parts | None:
        news.append(new)
        return await real(*a, new=new, **kw)
    monkeypatch.setattr(lists, "first_page", spy)
    async with entry(sockdir) as s:
        to = snapshot.keep(s.db, "test_bot", UID, "a", ["row-1", "row-2"], now=WHEN, tz=dt.timezone.utc)
        if live:
            await _live(s)
        await _dp(s).feed_update(s.bot, _go(s, to))
        (way, _, text), = _shown(s)
        assert way == ("editMessageText" if live else "sendMessage")
        assert news == [not live]                                # шапка списка из уведомления говорит, что он — на сейчас
        assert "row-1" in text and "row-2" in text and seen == [] and _toasts(s) == [None]
