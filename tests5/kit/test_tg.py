"""Самопроверка подставной сессии Bot API (`tests5/kit/tg.py`): запись полная и по порядку, ответы — те, что
код бота получил бы от Telegram, незаданный метод — провал, а не молчаливый ответ.
"""
from __future__ import annotations

import asyncio

import aiohttp
import pytest
from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.methods import GetMe, SendMessage
from aiogram.types import BotFullInfo, InlineKeyboardButton, InlineKeyboardMarkup

from tests5.kit.tg import ME, Tg, bad, forbidden, hang, net, not_found, ok, retry, server_error, too_large, unauthorized

TOKEN = "4242:" + "DUMMY" * 5
SENT = {"message_id": 7, "date": 0, "chat": {"id": 88, "type": "private"}, "text": "x"}


def _bot(tg: Tg) -> Bot:
    return Bot(TOKEN, session=tg)


async def test_every_method_is_recorded_in_order_with_chat_text_and_markup():
    tg = Tg().on("getMe", ok(ME)).on("sendMessage", ok(SENT))
    markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="a", callback_data="b")]])
    bot = _bot(tg)
    await bot.get_me()
    await bot.send_message(88, "hello", reply_markup=markup)
    assert tg.names() == ["getMe", "sendMessage"]
    sent = tg.sent[1]
    assert isinstance(sent, SendMessage) and isinstance(tg.sent[0], GetMe)
    assert (sent.chat_id, sent.text, sent.reply_markup) == (88, "hello", markup)


async def test_a_success_is_parsed_into_the_aiogram_type():
    me = await _bot(Tg().on("getMe", ok(ME)))(GetMe())
    assert isinstance(me, BotFullInfo) and (me.id, me.username) == (4242, "alpha_bot")


@pytest.mark.parametrize("reply, error", [(unauthorized(), TelegramUnauthorizedError),
                                           (not_found(), TelegramNotFound)])
async def test_a_refused_token_raises_what_aiogram_raises(reply, error):
    with pytest.raises(error):
        await _bot(Tg().on("getMe", reply)).get_me()


async def test_a_bad_request_carries_its_description():
    tg = Tg().on("sendMessage", bad("Bad Request: message is not modified"))
    with pytest.raises(TelegramBadRequest, match="message is not modified"):
        await _bot(tg).send_message(88, "x")


@pytest.mark.parametrize("reply, error", [(forbidden(), TelegramForbiddenError),
                                           (too_large(), TelegramEntityTooLarge),
                                           (server_error(), TelegramServerError)])
async def test_refusals_of_a_chat_a_file_and_the_server_raise_what_aiogram_raises(reply, error):
    with pytest.raises(error):
        await _bot(Tg().on("sendMessage", reply)).send_message(88, "x")


async def test_too_many_requests_carries_the_pause():
    with pytest.raises(TelegramRetryAfter) as e:
        await _bot(Tg().on("sendMessage", retry(17))).send_message(88, "x")
    assert e.value.retry_after == 17


async def test_a_network_failure_names_its_cause_like_aiogram():
    tg = Tg().on("getMe", net(connect=True), net(connect=False))
    with pytest.raises(TelegramNetworkError) as first:
        await _bot(tg).get_me()
    assert isinstance(first.value.original, aiohttp.ClientConnectorError)
    with pytest.raises(TelegramNetworkError) as second:
        await _bot(tg).get_me()
    assert isinstance(second.value.original, asyncio.TimeoutError)


async def test_replies_go_in_order_and_the_last_one_stays():
    tg = Tg().on("getMe", unauthorized(), ok(ME))
    with pytest.raises(TelegramUnauthorizedError):
        await _bot(tg).get_me()
    assert (await _bot(tg).get_me()).id == 4242
    assert (await _bot(tg).get_me()).id == 4242
    assert tg.names() == ["getMe"] * 3


async def test_a_method_without_a_reply_fails_and_is_still_recorded():
    tg = Tg()
    with pytest.raises(AssertionError, match="getMe"):
        await _bot(tg).get_me()
    assert tg.names() == ["getMe"]


async def test_reset_forgets_the_replies_but_not_the_record():
    tg = Tg().on("getMe", ok(ME))
    await _bot(tg).get_me()
    tg.reset("getMe").on("getMe", unauthorized())
    with pytest.raises(TelegramUnauthorizedError):
        await _bot(tg).get_me()
    assert len(tg.sent) == 2


async def test_a_hanging_reply_waits_until_cancelled():
    tg = Tg().on("getMe", hang())
    task = asyncio.ensure_future(_bot(tg).get_me())
    for _ in range(100):
        if tg.sent:
            break
        await asyncio.sleep(0.01)
    assert tg.sent and not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_closing_is_counted():
    tg = Tg()
    await _bot(tg).session.close()
    assert tg.closed == 1
