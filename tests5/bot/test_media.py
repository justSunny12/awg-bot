"""Экраны с картинкой (`bot/media.py`), доставка картинок (`bot/tg/send.photos`) и их учёт посредником сообщений.

Свойства: картинка встаёт правкой и на место текста, и на место картинки; текст на место картинки и отвергнутая правка —
новым сообщением, которое становится живым меню, а нажатое удаляется, и только после отправки; не удалилось — гаснет;
альбом — служебный, уходит уборкой; место — вкладка нажатого; запись сообщения, ставшего картинкой, правится подписью.

Цена ошибки: шаг гайда не показался, а прежний уже удалён — человек без меню; два сообщения с кнопками; живым осталось
удалённое, и следующее меню погасило не то; объявление с картинками остаётся в чате после возврата в меню.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import media, show
from awgbot.bot.keyboards.common import hide_only
from awgbot.bot.lists.msgs.watch import Watch
from awgbot.bot.place import Place
from awgbot.bot.store import content, msgs, nav
from awgbot.bot.tg import send as tg_send
from tests5.bot import _live
from tests5.bot._chat import CANT_EDIT, WHEN, telegram
from tests5.bot._live import db  # noqa: F401 — фикстура
from tests5.kit.tg import Tg, bad, ok

CH, TAB = 7, 31
HERE = Place(CH)
KB = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="a", callback_data="b")]])


@pytest.fixture
def chat():
    return telegram()


async def _menu(bot: Any, db: Any) -> int:
    return await show.send_menu_to(bot, db, HERE, "menu", KB)


def _steps(tg: Any) -> list[str]:
    return [name for name, _ in tg.calls]


def _in_tab(cb: CallbackQuery, bot: Any) -> CallbackQuery:
    message = cb.message.model_copy(update={"message_thread_id": TAB, "is_topic_message": True})
    return cb.model_copy(update={"message": message}).as_(bot)


async def test_a_picture_takes_the_place_of_the_text_and_then_of_the_picture(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    first = await media.screen(tg.press(CH, mid), db, "step 1", KB, "file-1")
    second = await media.screen(tg.press(CH, mid), db, "step 2", KB, BufferedInputFile(b"x", filename="s.jpg"))
    assert _steps(tg) == ["sendMessage", "editMessageMedia", "editMessageMedia"]
    assert first is not None and second is not None and first.message_id == second.message_id == mid
    assert second.photo and second.photo[-1].file_id == "up:s.jpg" and second.caption == "step 2"
    assert nav.live(db, HERE) == mid and tg.alive(CH) == [mid]


async def test_the_same_picture_is_silently_the_same_screen(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    await media.screen(tg.press(CH, mid), db, "step", KB, "f")
    assert await media.screen(tg.press(CH, mid), db, "step", KB, "f") is None
    assert "sendPhoto" not in _steps(tg) and tg.alive(CH) == [mid]


async def test_text_in_place_of_a_picture_is_sent_first_and_then_the_picture_is_deleted(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    await media.screen(tg.press(CH, mid), db, "step", KB, "f")
    del tg.calls[:]
    assert await media.screen(tg.press(CH, mid), db, "text", KB) is None
    assert _steps(tg) == ["sendMessage", "deleteMessage"]
    new = nav.live(db, HERE)
    assert new != mid and tg.alive(CH) == [new] and tg.chats[CH][new]["text"] == "text"


async def test_a_text_step_after_a_text_step_is_the_usual_edit(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    await media.screen(tg.press(CH, mid), db, "text", KB)
    assert _steps(tg) == ["sendMessage", "editMessageText"] and nav.live(db, HERE) == mid


async def test_a_refused_picture_edit_comes_anew_and_an_undeletable_menu_goes_dim(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    tg.refuse("editMessageMedia", CANT_EDIT)
    tg.stuck.add((CH, mid))
    sent = await media.screen(tg.press(CH, mid), db, "step", KB, "f")
    assert sent is not None and nav.live(db, HERE) == sent.message_id
    assert tg.has(CH, mid) and tg.alive(CH) == [sent.message_id], "два сообщения с кнопками"


async def test_a_failed_send_leaves_the_pressed_menu_with_its_buttons(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    tg.refuse("editMessageMedia", CANT_EDIT)
    tg.fail["sendPhoto"] = ["Bad Request: file is too big"]
    with pytest.raises(Exception, match="too big"):
        await media.screen(tg.press(CH, mid), db, "step", KB, "f")
    assert tg.alive(CH) == [mid] and nav.live(db, HERE) == mid


async def test_a_press_under_an_earlier_message_dims_the_live_menu_of_the_chat(chat, db):
    bot, tg = chat
    old = await _menu(bot, db)
    tg.chats[CH][old]["kb"] = KB
    live = tg.post(CH, "other", KB)
    nav.touch(db, HERE, live)
    await media.screen(tg.press(CH, old), db, "step", KB, "f")
    assert nav.live(db, HERE) == old and tg.alive(CH) == [old]


async def test_the_screen_that_comes_anew_stays_in_the_tab_of_the_press(chat, db):
    bot, tg = chat
    mid = await _menu(bot, db)
    tg.refuse("editMessageMedia", CANT_EDIT)
    await media.screen(_in_tab(tg.press(CH, mid), bot), db, "step", KB, "f")
    pictured = nav.live(db, Place(CH, TAB))
    await media.screen(_in_tab(tg.press(CH, pictured), bot), db, "text", KB)
    assert [m.message_thread_id for name, m in tg.calls[1:] if name.startswith("send")] == [TAB, TAB]


async def test_an_album_is_service_content_with_the_caption_at_the_first(chat, db):
    bot, tg = chat
    sent = await media.album(tg.says(CH), db, ["a", "b", "c"], "caption")
    assert [m.caption for m in sent] == ["caption", "", ""]
    assert content.pop(db, HERE) == [m.message_id for m in sent]
    (one,) = await media.album(tg.says(CH), db, ["a"], "")
    assert _steps(tg) == ["sendMediaGroup", "sendPhoto"] and tg.calls[-1][1].caption is None and one.photo


# ── доставка ─────────────────────────────────────────────────────────────────

async def test_pictures_are_delivered_in_the_pace_to_the_place_with_the_number_of_the_first():
    album = [_live.msg(5), _live.msg(6)]
    tg = Tg().on("sendMediaGroup", ok(album)).on("sendPhoto", ok(_live.msg(7)))
    bot, pace = _live.bot(tg), _live.pace()
    got = await tg_send.photos(bot, Place(CH, TAB), ["a", "b"], "c", silent=True, pace=pace)
    one = await tg_send.photos(bot, Place(CH), ["a"], "c", silent=False, pace=pace)
    assert (got, one) == (tg_send.Sent("ok", 5), tg_send.Sent("ok", 7))
    assert [(m.chat_id, m.message_thread_id, m.disable_notification) for m in tg.sent] == [(CH, TAB, True), (CH, None, False)]


async def test_pictures_telegram_refused_are_an_outcome_not_an_exception():
    tg = Tg().on("sendMediaGroup", bad("Bad Request: can't parse entities: x"))
    assert await tg_send.photos(_live.bot(tg), HERE, ["a", "b"], "<q>", silent=False, pace=_live.pace()) == \
        tg_send.Sent("markup")


# ── учёт ─────────────────────────────────────────────────────────────────────

async def test_the_record_of_a_text_turned_into_a_picture_follows_it(chat, db):
    """Итог меню, ставшего картинкой, следом больше не станет; запись с «Скрыть» правится дальше как подпись."""
    bot, tg = chat
    bot.session.middleware(Watch(db, spawn=lambda c: c.close(), now=lambda: WHEN))
    noted = await show.send_menu_to(bot, db, HERE, "menu", KB, note="done")
    assert (msgs.get(db, CH, noted) or pytest.fail("итог не записан")).note
    await media.screen(tg.press(CH, noted), db, "step", KB, "f")
    left = msgs.get(db, CH, noted)
    assert left is None or not left.note
    await media.screen(tg.press(CH, noted), db, "kept", hide_only(), "g")
    rec = msgs.get(db, CH, noted)
    assert rec is not None and rec.cap, "гашение и правка пойдут текстом, а его у картинки нет"
