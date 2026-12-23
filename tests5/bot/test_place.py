"""Место показа (`bot/place.py`): вкладка берётся из сообщения и доходит до каждой отправки нового сообщения.

Цена ошибки: экран, итог или выданный ключ уходит в общую вкладку, когда человек работает в другой, — ответа на своё
нажатие он не видит; номер ветки ответов, принятый за вкладку, — отказ Telegram вместо экрана.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, CallbackQuery, Chat, InaccessibleMessage, Message, User

from awgbot.bot import live, outcome, paging, screens, show
from awgbot.bot.events.compose import Note
from awgbot.bot.handlers import stale
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.bot.tg import send as tg_send
from tests5.bot import _live
from tests5.bot._chat import NO_TEXT, telegram
from tests5.bot._live import db  # noqa: F401 — фикстура
from tests5.kit.tg import Tg, ok

CH, TAB = 7, 31
WHEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
TOPIC = {"message_thread_id": TAB, "is_topic_message": True}


@pytest.fixture
def chat():
    return telegram()


def _message(mid: int = 5, **extra: Any) -> Message:
    return Message(message_id=mid, date=WHEN, chat=Chat(id=CH, type="private"), text="x", **extra)


def _press(bot, mid: int, **extra: Any) -> CallbackQuery:
    return CallbackQuery(id="q", from_user=User(id=CH, is_bot=False, first_name="P"), chat_instance="c", data="x",
                         message=_message(mid, **extra).as_(bot)).as_(bot)


def _threads(tg) -> list[int | None]:
    """Вкладки отправок нового по порядку."""
    return [m.message_thread_id for name, m in tg.calls if name.lower().startswith("send")]


# ── откуда место ─────────────────────────────────────────────────────────────

def test_the_place_of_a_message_is_its_chat_and_its_tab():
    assert Place.of(_message(**TOPIC)) == Place(CH, TAB)
    assert Place.of(_message()) == Place(CH) and Place(CH).thread is None


def test_a_reply_thread_without_the_topic_sign_is_not_a_tab():
    assert Place.of(_message(message_thread_id=TAB)) == Place(CH)


def test_a_message_telegram_no_longer_gives_is_of_the_common_tab():
    assert Place.of(InaccessibleMessage(chat=Chat(id=CH, type="private"), message_id=5, date=0)) == Place(CH)


def test_the_origin_of_a_press_names_the_tab_of_the_message_under_it(chat):
    bot, _ = chat
    assert show.origin(_press(bot, 9, **TOPIC)) == (bot, Place(CH, TAB), 9)


# ── показ ────────────────────────────────────────────────────────────────────

async def test_a_new_menu_goes_to_the_tab_it_is_told(chat, db):
    bot, tg = chat
    await show.send_menu_to(bot, db, Place(CH, TAB), "a", None)
    await show.send_menu(_message(**TOPIC).as_(bot), db, "b", None)
    await show.send_menu_to(bot, db, Place(CH), "c", None)
    assert _threads(tg) == [TAB, TAB, None]


async def test_a_screen_that_cannot_be_edited_is_sent_anew_to_the_same_tab(chat, db):
    bot, tg = chat
    mid = tg.post(CH, "old")
    tg.refuse("editMessageText", NO_TEXT)
    await show.edit(_press(bot, mid, **TOPIC), db, "new")
    assert _threads(tg) == [TAB]


async def test_the_target_below_the_trace_goes_to_the_tab_of_the_press(chat, db):
    bot, tg = chat
    mid = tg.post(CH, "old")

    async def target() -> Any:
        return "target", None
    await outcome.done_anew(_press(bot, mid, **TOPIC), db, "trace", target, {})
    assert _threads(tg) == [TAB]


async def test_the_screen_after_the_input_is_drawn_for_the_tab_and_sent_to_it(chat, db, monkeypatch):
    monkeypatch.setattr(screens, "_BUILDERS", {})
    bot, tg = chat
    seen: list[Any] = []

    async def build(ref: int, **ctx: Any) -> Any:
        seen.append(ctx["place"])
        return "screen", None
    screens.register("scr", build)
    state = FSMContext(MemoryStorage(), StorageKey(bot_id=bot.id, chat_id=CH, user_id=CH))
    await show.back_to_context(_message(**TOPIC).as_(bot), db, {"ctx_kind": "scr", "ctx_ref": 1}, state=state)
    assert seen == [Place(CH, TAB)] and _threads(tg) == [TAB]


async def test_a_link_opened_with_no_live_menu_shows_the_screen_in_its_tab(chat, db):
    bot, tg = chat
    await show.show_parts(_message(**TOPIC).as_(bot), db, "s", None, new=True)
    assert _threads(tg) == [TAB]


async def test_a_stale_button_brings_the_main_to_its_tab(chat, db):
    bot, tg = chat
    mid = tg.post(CH, "old")
    got: list[Place] = []

    async def main(_bot: Any, place: Place, **_: Any) -> None:
        got.append(place)
    await stale.answer_stale(_press(bot, mid, **TOPIC), main)
    assert got == [Place(CH, TAB)]


def test_pages_of_one_list_in_two_tabs_are_apart():
    paging.remember(Place(CH, TAB), "tabs", 0, 3)
    assert (paging.page_of(Place(CH, TAB), "tabs"), paging.page_of(Place(CH), "tabs")) == (3, 0)
    paging.forget(Place(CH, TAB), "tabs")


def test_one_message_is_one_menu_whatever_forgets_it(db):
    """Снятие по номеру сообщения вкладки не спрашивает: номер в чате один."""
    nav.touch(db, Place(CH, TAB), 10)
    nav.drop_live(db, CH, 10)
    assert nav.live(db, Place(CH, TAB)) is None


# ── доставка ─────────────────────────────────────────────────────────────────

async def test_the_delivery_sends_text_and_files_to_the_tab():
    tg = Tg().on("sendMessage", ok(_live.msg(1)), ok(_live.msg(2))).on("sendDocument", ok(_live.msg(3)))
    bot, pace, place = _live.bot(tg), _live.pace(), Place(CH, TAB)
    await tg_send.send(bot, place, "x", None, silent=False, pace=pace)
    await tg_send.persist(bot, place, "x", None, pace=pace)
    await tg_send.documents(bot, place, [BufferedInputFile(b"x", filename="f")], "", silent=False, pace=pace)
    assert [(m.chat_id, m.message_thread_id) for m in tg.sent] == [(CH, TAB)] * 3


async def test_the_first_line_of_a_live_key_goes_to_the_tab_and_the_next_edits_it(db):
    tg = Tg().on("sendMessage", ok(_live.msg(500))).on("editMessageText", ok(_live.msg(500)))
    for seq in (1, 2):
        await live.deliver(None, _live.bot(tg), db, Place(CH, TAB), _live.line("fleet:5", seq),  # type: ignore[arg-type]
                           Note(f"s{seq}", None, False), pace=_live.pace())
    assert tg.names() == ["sendMessage", "editMessageText"]
    assert tg.sent[0].message_thread_id == TAB and tg.sent[1].message_id == 500
