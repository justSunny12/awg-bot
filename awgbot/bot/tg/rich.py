"""rich.py — отправка и правка богатого сообщения: единственное место, где его вид отдаётся Telegram.

Тело — строка HTML из блоков `render/textfmt/rich`. Старый текст с «\\n» сюда не годится: перевод строки внутри
абзаца Telegram читает пробелом. Адреса, порты и номера в тексте Telegram сам не подсвечивает: нажимается только
то, что нажимаемым сделали мы.

Темпа, повторов и разбора отказов здесь нет: отказ Telegram уходит вызывающему исключением aiogram, как у
обычного сообщения.
"""
from __future__ import annotations

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InputRichMessage, Message

from awgbot.bot.place import Place
from awgbot.render.textfmt import rich


def _body(html: str) -> InputRichMessage:
    return InputRichMessage(html=rich.filled(html), skip_entity_detection=True)


async def send(bot: Bot, place: Place, html: str, markup: InlineKeyboardMarkup | None, *,
               silent: bool = False) -> Message:
    """Новое сообщение на место `place`; `silent` — без звука."""
    return await bot.send_rich_message(chat_id=place.chat, rich_message=_body(html), message_thread_id=place.thread,
                                       reply_markup=markup, disable_notification=silent)


async def edit(bot: Bot, chat: int, message: int, html: str, markup: InlineKeyboardMarkup | None) -> Message | bool:
    """Правка сообщения `message`; без клавиатуры в запросе Telegram её снимает."""
    return await bot.edit_message_text(chat_id=chat, message_id=message, rich_message=_body(html), reply_markup=markup)


__all__ = ["edit", "send"]
