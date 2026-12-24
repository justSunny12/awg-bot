"""body.py — одно тело сообщения, обычное или богатое: вид узнаётся по самому тексту (`rich.is_page`).

Экраны, меню и уведомления шлются отсюда: вызывающему вид знать незачем, а правка меняет его свободно — Telegram
принимает и богатое на месте обычного, и наоборот. Темпа и разбора отказов здесь нет, как в `tg/rich.py`.
"""
from __future__ import annotations

from typing import Final

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, Message

from awgbot.bot.place import Place
from awgbot.bot.tg import rich as tg_rich
from awgbot.render.textfmt import rich

# экраны несут ссылки на самого бота (t.me/…): превью-вложение им не нужно никогда
NO_PREVIEW: Final = LinkPreviewOptions(is_disabled=True)


async def send(bot: Bot, place: Place, html: str, markup: InlineKeyboardMarkup | None, *,
               silent: bool = False) -> Message:
    """Новое сообщение на место `place`; `silent` — без звука."""
    if rich.is_page(html):
        return await tg_rich.send(bot, place, html, markup, silent=silent)
    return await bot.send_message(place.chat, html, message_thread_id=place.thread, reply_markup=markup,
                                  disable_notification=silent, link_preview_options=NO_PREVIEW)


async def edit(bot: Bot, chat: int, message: int, html: str, markup: InlineKeyboardMarkup | None) -> Message | bool:
    """Правка текста сообщения `message`; без клавиатуры в запросе Telegram её снимает."""
    if rich.is_page(html):
        return await tg_rich.edit(bot, chat, message, html, markup)
    return await bot.edit_message_text(text=html, chat_id=chat, message_id=message, reply_markup=markup,
                                       link_preview_options=NO_PREVIEW)


__all__ = ["NO_PREVIEW", "edit", "send"]
