"""restart.py — обещание перезапуска: «вернётся через несколько секунд» исполняет бот.

Перезапускается агент, процесс бота остаётся и узнаёт о перезапуске потерей и возвратом соединения. Перед
перезапуском обработчик правит живое меню в «🔁 Бот перезапускается…» и ставит обещание на это сообщение
(`promise`; одно — новое заменяет прежнее). На привете после возврата агента `fulfil` забирает обещание
(одноразово: следующий возврат давно исполненное не трогает), правит сообщение в «✅ Бот успешно перезапущен» без
кнопок и шлёт главную роли новым сообщением в тот же чат. Сообщения уже нет — правка молча пропускается, главная
приходит всё равно: остаться без меню человек не должен. Главная читается от имени человека этого чата.
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable

from aiogram import Bot

from awgbot.bot.agent import acting
from awgbot.bot.store import Db, meta
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import send as tg
from awgbot.render import chat as words

log = logging.getLogger("awgbot.bot.restart")

# главная роли новым сообщением в чат: её даёт сборка процесса (экран главной)
Panel = Callable[[Bot, int], Awaitable[None]]


async def promise(db: Db, chat: int, message: int) -> None:
    """Обещание на сообщении `message` чата `chat`: исполнит его следующий привет агента."""
    await db.run(meta.set_restart, chat, message)


async def fulfil(bot: Bot, db: Db, panel: Panel, *, pace: tg_pace.Pace | None = None) -> int | None:
    """Исполнить обещание, если оно есть; ответ — чат, где исполнено (None — обещания не было)."""
    held = await db.run(meta.pop_restart)
    if held is None:
        return None
    chat, message = held
    sent = await tg.edit(bot, chat, message, words.BOT_RESTARTED, None, pace=pace or tg_pace.of(bot))
    if not sent.done:
        log.info("restart: обещание в чате %d не исправлено (%s) — главная всё равно", chat, sent.outcome)
    with acting(f"telegram:{chat}"):
        await panel(bot, chat)
    return chat


__all__ = ["Panel", "fulfil", "promise"]
