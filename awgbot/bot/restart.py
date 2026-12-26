"""restart.py — обещание перезапуска: «вернётся через несколько секунд» исполняет бот.

Перезапускается агент, процесс бота остаётся и узнаёт о перезапуске потерей и возвратом соединения. Перед
перезапуском обработчик правит живое меню в «🔁 Бот перезапускается…» и ставит обещание на это сообщение
(`promise`; одно — новое заменяет прежнее). На привете после возврата агента `fulfil` забирает обещание
(одноразово: следующий возврат давно исполненное не трогает), правит сообщение в «✅ Бот успешно перезапущен» без
кнопок и шлёт главную роли новым сообщением в тот же чат. Сообщения уже нет — правка молча пропускается, главная
приходит всё равно: остаться без меню человек не должен. Правка — одна попытка: любой отказ (и пауза 429) её
пропускает, главная не ждёт. Главная читается от имени человека этого чата.

Приказ перезапуска отказан — обещание снимается (`withdraw`): иначе следующий возврат агента, по любой причине,
объявил бы перезапуск, которого не было.
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable

from aiogram import Bot

from awgbot.bot.agent import acting
from awgbot.bot.live import UNEDITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db, meta, nav
from awgbot.bot.tg import pace as tg_pace
from awgbot.render import chat as words

log = logging.getLogger("awgbot.bot.restart")

# главная роли новым сообщением на место: её даёт сборка процесса (экран главной)
Panel = Callable[[Bot, Place], Awaitable[None]]


async def promise(db: Db, chat: int, message: int) -> None:
    """Обещание на сообщении `message` чата `chat`: исполнит его следующий привет агента."""
    await db.run(meta.set_restart, chat, message)


async def withdraw(db: Db, chat: int, message: int) -> None:
    """Снять обещание этого сообщения: перезапуска не будет. Обещание соседнего чата, чей приказ принят, остаётся."""
    await db.run(meta.drop_restart, chat, message)


async def fulfil(bot: Bot, db: Db, panel: Panel, *, pace: tg_pace.Pace | None = None) -> int | None:
    """Исполнить обещание, если оно есть; ответ — чат, где исполнено (None — обещания не было)."""
    held = await db.run(meta.pop_restart)
    if held is None:
        return None
    chat, message = held
    # не `tg.edit`: тот ждёт паузу 429 и повторяет, а главная не должна ждать отчёта о перезапуске
    await (pace or tg_pace.of(bot)).turn(chat)
    try:
        await bot.edit_message_text(words.BOT_RESTARTED, chat_id=chat, message_id=message, reply_markup=None)
    except UNEDITED as e:
        log.info("restart: обещание в чате %d не исправлено (%s) — главная всё равно", chat, type(e).__name__)
    # отчёт остаётся в чате: с указателем живого меню главная удалила бы его как прежнее меню
    await db.run(nav.drop_live, chat, message)
    with acting(f"telegram:{chat}"):
        await panel(bot, Place(chat))
    return chat


__all__ = ["Panel", "fulfil", "promise", "withdraw"]
