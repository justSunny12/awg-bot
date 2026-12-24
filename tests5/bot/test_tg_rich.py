"""Отправка и правка богатого сообщения (`bot/tg/rich`): что именно уходит в Telegram.

Цена ошибки: тело обычным текстом — человек видит теги; без запрета подсветки — нажимаемые адреса и порты; забытая
вкладка — экран не там, где человек; забытая клавиатура правки — меню без панели.
"""
from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest

from awgbot.bot.place import Place
from awgbot.bot.tg import rich
from awgbot.render.textfmt import rich as blocks
from tests5.bot import _chat
from tests5.bot._msgs import CHAT, MENU

BODY = blocks.head("a") + blocks.para("10.0.0.1:443", blocks.go("cl-7", "b"))


async def test_a_send_carries_the_body_the_tab_and_the_keyboard():
    bot, tg = _chat.telegram()
    sent = await rich.send(bot, Place(CHAT, 9), BODY, MENU, silent=True)
    (name, m), = tg.calls
    assert name == "sendRichMessage" and (m.chat_id, m.message_thread_id) == (CHAT, 9)
    assert m.rich_message.html == BODY and m.rich_message.skip_entity_detection is True
    assert m.reply_markup == MENU and m.disable_notification is True
    assert tg.has(CHAT, sent.message_id)


async def test_a_send_has_sound_unless_asked():
    bot, tg = _chat.telegram()
    await rich.send(bot, Place(CHAT), BODY, None)
    assert not tg.calls[0][1].disable_notification


async def test_an_edit_replaces_the_body_and_the_keyboard_of_the_same_message():
    bot, tg = _chat.telegram()
    mid = tg.post(CHAT, "x")
    await rich.edit(bot, CHAT, mid, BODY, MENU)
    (name, m), = tg.calls
    assert name == "editMessageText" and m.text is None and m.rich_message.skip_entity_detection is True
    assert (tg.chats[CHAT][mid]["text"], tg.chats[CHAT][mid]["kb"], tg.chats[CHAT][mid]["rich"]) == (BODY, MENU, True)


async def test_a_refusal_goes_up_as_it_is():
    bot, tg = _chat.telegram()
    mid = (await rich.send(bot, Place(CHAT), BODY, MENU)).message_id
    with pytest.raises(TelegramBadRequest, match="not modified"):
        await rich.edit(bot, CHAT, mid, BODY, MENU)
