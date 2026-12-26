"""«печатает…» в шапке чата: знак стоит, пока идёт дело, повторяется и гаснет вместе с ним; его отказ делу не мешает, а отказ
дела проходит наружу.

Цена ошибки: пароль ящика проверяется 20 секунд, а человек видит немой экран и шлёт пароль второй раз; знак остаётся после
ответа; сбой знака срывает подключение ящика.
"""
from __future__ import annotations

import asyncio

import pytest
from aiogram import Bot

from awgbot.bot.tg import typing as module
from awgbot.bot.tg.typing import typing
from tests5.kit.tg import Tg, bad, ok

CHAT = 7


def _shown(tg: Tg) -> list[tuple[int, str]]:
    return [(m.chat_id, str(m.action)) for m in tg.sent if m.__api_method__ == "sendChatAction"]


async def _until(tg: Tg, n: int) -> None:
    async with asyncio.timeout(5):
        while len(_shown(tg)) < n:
            await asyncio.sleep(0)


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr(module, "EVERY_S", 0.0)
    tg = Tg()
    tg.on("sendChatAction", ok(True))
    return Bot("1:DUMMY", session=tg), tg


async def test_the_sign_is_repeated_while_the_work_goes_on_and_stops_with_it(bot):
    it, tg = bot
    async with typing(it, CHAT):
        await _until(tg, 3)
    seen = len(_shown(tg))
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(_shown(tg)) == seen and set(_shown(tg)) == {(CHAT, "typing")}


async def test_a_refused_sign_does_not_break_the_work(bot):
    it, tg = bot
    tg.reset("sendChatAction").on("sendChatAction", bad("chat not found"))
    async with typing(it, CHAT):
        await _until(tg, 1)
        done = True
    assert done


async def test_a_failure_of_the_work_goes_out_and_takes_the_sign_off(bot):
    it, tg = bot
    with pytest.raises(KeyError):
        async with typing(it, CHAT):
            await _until(tg, 1)
            raise KeyError("x")
    seen = len(_shown(tg))
    await asyncio.sleep(0)
    assert len(_shown(tg)) == seen
