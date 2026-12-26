"""Помощники диалогов ввода, общие для разделов (`bot/show.py`): ввод человека служебный, пропавший объект — диалог
закрыт и главная.

Свойства: ввод, отмеченный служебным, уходит при возврате вместе с приглашением; объект пропал — данные диалога
сброшены, экрана-контекста не ищут, главная роли новым сообщением получает данные обновления как есть.

Цена ошибки: ввод человека (имя, число) копится в чате; закрытый диалог передаёт свои данные следующему приглашению;
пропавший объект оставляет человека без меню.
"""
from __future__ import annotations

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import screens, show
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store
from awgbot.render.textfmt.atoms import fail
from tests5.bot._chat import BOT_ID, telegram

CH = 7


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.fixture(autouse=True)
def _no_screens(monkeypatch):
    monkeypatch.setattr(screens, "_BUILDERS", {})


def state() -> FSMContext:
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=BOT_ID, chat_id=CH, user_id=CH))


def builder(name: str, seen: list):
    async def build(ref, **ctx):
        seen.append((name, ref, ctx))
        return name, InlineKeyboardMarkup(inline_keyboard=[])
    return build


async def test_kept_input_is_removed_on_the_return(db):
    bot, tg = telegram()
    seen: list = []
    screens.register("card", builder("card", seen))
    typed = tg.says(CH, "Имя")
    other = tg.says(CH, "своё")
    await show.keep_input(db, typed)
    await show.back_to_context(typed, db, {"ctx_kind": "card", "ctx_ref": 3})
    assert not tg.has(CH, typed.message_id) and tg.has(CH, other.message_id)
    assert [s[:2] for s in seen] == [("card", 3)]


async def test_a_gone_object_closes_the_dialog_and_draws_the_main_screen(db):
    bot, tg = telegram()
    seen: list = []
    screens.register("card", builder("card", seen))
    screens.register("main", builder("main", seen))
    st = state()
    await st.set_state("x:name")
    await st.update_data(ctx_kind="card", ctx_ref=3, target=9)
    typed = tg.says(CH, "Имя")
    await show.keep_input(db, typed)
    await show.gone(typed, db, st, {"link": "L", "role": "admin"})
    assert await st.get_data() == {} and await st.get_state() is None
    assert [(name, ref) for name, ref, _ in seen] == [("main", 0)]
    assert seen[0][2]["link"] == "L" and seen[0][2]["role"] == "admin" and seen[0][2]["state"] is st
    assert tg.chats[CH][nav.live(db, Place(CH))]["text"] == "main" and not tg.has(CH, typed.message_id)


async def test_the_refusal_of_an_input_is_said_even_when_no_screen_can_be_drawn(db):
    bot, tg = telegram()
    typed = tg.says(CH, "Имя")
    await show.back_to_context(typed, db, {}, fail="нельзя")
    assert [m.text for name, m in tg.calls if name == "sendMessage"] == [fail("Нельзя")] and nav.live(db, Place(CH)) is None
    await show.back_to_context(typed, db, {})
    assert len([name for name, _ in tg.calls if name == "sendMessage"]) == 1
