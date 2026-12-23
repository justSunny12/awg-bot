"""«✖️ Отмена» под приглашением к вводу (`bot/handlers/cancel.py`) в диспетчере роли сервера: экран-контекст
реестра с `ref` из кнопки, нет вида — главная; диалог сброшен, отметки отложенного выбора целы; приглашение снято
из служебных.

Цена ошибки: отмена уходит в «кнопка устарела», теряет неприменённый выбор или оставляет приглашение служебным —
и уборка при возврате в меню сносит живое меню.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import routers, screens
from awgbot.bot.callbacks import CancelCB, Menu
from awgbot.bot.handlers import pick
from awgbot.bot.place import Place
from awgbot.bot.store import content
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

KIND = "test.cancel"
UID, MID = 7, 500
SEEN: list[tuple[int, dict[str, Any]]] = []
MARKUP = InlineKeyboardMarkup(inline_keyboard=[[]])


async def _screen(ref: int, **ctx: Any) -> screens.Parts:
    SEEN.append((ref, ctx))
    return "context", InlineKeyboardMarkup(inline_keyboard=[[{"text": "x", "callback_data": Menu(action="x").pack()}]])


screens.register(KIND, _screen)


def _dp(s):
    s.tg.on("editMessageText", ok(True))
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _dialog(dp, s) -> FSMContext:
    state = FSMContext(dp.storage, StorageKey(bot_id=s.bot.id, chat_id=UID, user_id=UID))
    await state.set_state("EditName:value")
    await state.update_data(ctx_kind=KIND, ctx_ref=5, other=1)
    await pick.store(state, "rf:5", {3: True})
    await s.db.run(content.add, Place(UID), MID)
    return state


async def test_cancel_shows_the_context_screen_keeps_the_marks_and_drops_the_prompt_from_service_messages(sockdir):
    async with entry(sockdir) as s:
        dp = _dp(s)
        state = await _dialog(dp, s)
        SEEN.clear()
        await dp.feed_update(s.bot, s.presses(UID, CancelCB(kind=KIND, ref=5).pack(), mid=MID))
        assert [ref for ref, _ in SEEN] == [5]
        assert SEEN[0][1]["place"] == Place(UID) and SEEN[0][1]["role"] == "admin"
        assert await state.get_state() is None
        assert await state.get_data() == {pick.KEY: {"scope": "rf:5", "marks": {"3": True}}}
        assert await s.db.run(content.pop, Place(UID)) == []
        names = s.tg.names()
        assert "answerCallbackQuery" in names and names[-1] == "editMessageText"


async def test_cancel_to_a_kind_without_a_screen_shows_the_main(sockdir, monkeypatch):
    shown: list[dict[str, Any]] = []

    async def main(ref: int, **ctx: Any) -> screens.Parts:
        shown.append(ctx)
        return "main", MARKUP
    monkeypatch.setitem(screens._BUILDERS, ("main", None), main)
    async with entry(sockdir) as s:
        dp = _dp(s)
        await dp.feed_update(s.bot, s.presses(UID, CancelCB(kind="test.none", ref=9).pack(), mid=MID))
        assert len(shown) == 1 and shown[0]["place"] == Place(UID)
        assert s.tg.names()[-1] == "editMessageText"


@pytest.mark.parametrize("word", ["server"])
def test_cancel_stands_before_home_and_the_sections(word):
    names = [r.name for r in routers.routers_for(word, lambda *a, **k: None)]
    assert names.index("cancel") < names.index("home")
    assert names.index("cancel") < len(names) - 1
