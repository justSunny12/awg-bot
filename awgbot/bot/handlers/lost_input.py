"""lost_input.py — текст, присланный в приглашение, чей диалог пропал.

Диалоги живут в памяти процесса: после перезапуска бота приглашение («пришли ключевую фразу», «пароль ящика») висит в
чате, а принять ответ некому. Ввод бывает секретом, и убирают его обработчики состояний, которых уже нет, — поэтому
присланное убирается здесь, а на месте приглашения — главная роли со словами, что ввод закрыт. Приглашения в живом меню
нет — текст ни к чему не относится: молча, как всегда. Регистрируется после разделов: пока диалог есть, текст берут они.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.bot import show, tidy
from awgbot.bot.place import Place
from awgbot.bot.store import Db, content, nav
from awgbot.render import chat


async def on_text(message: Message, state: FSMContext, db: Db, **data: Any) -> None:
    place = Place.of(message)
    live = await db.run(nav.live, place)
    if live is None or not await db.run(content.asked, place, live):
        raise SkipHandler()
    await tidy.forget_secret(message)
    await show.back_to_context(message, db, {}, fail=chat.INPUT_LOST, state=state, **data)


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер: один и тот же в два не включить."""
    router = Router(name="lost_input")
    router.message(F.text, StateFilter(None))(on_text)
    return router


__all__ = ["make_router", "on_text"]
