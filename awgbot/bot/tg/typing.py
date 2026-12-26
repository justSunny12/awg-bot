"""typing.py — «печатает…» в шапке чата, пока бот занят дольше обычного, а ответить на экране ещё нечем: знак ставит сам
Telegram, слов и кнопок он не требует. Живёт он около пяти секунд — до конца дела повторяется. Не ушёл — не беда: дело
важнее знака.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Final

from aiogram import Bot
from aiogram.enums import ChatAction

log = logging.getLogger("awgbot.bot.tg")

EVERY_S: Final = 4.0                     # чаще, чем Telegram гасит знак


async def _repeat(bot: Bot, chat: int) -> None:
    try:
        while True:
            await bot.send_chat_action(chat, ChatAction.TYPING)
            await asyncio.sleep(EVERY_S)
    except Exception as e:                                 # noqa: BLE001 — отмена задачи проходит мимо
        log.info("«печатает» в чате %d не показано: %s", chat, type(e).__name__)


@contextlib.asynccontextmanager
async def typing(bot: Bot, chat: int) -> AsyncIterator[None]:
    """Знак стоит, пока идёт тело."""
    task = asyncio.ensure_future(_repeat(bot, chat))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


__all__ = ["EVERY_S", "typing"]
