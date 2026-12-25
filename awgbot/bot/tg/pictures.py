"""pictures.py — отправка картинок одним запросом: одна — фото, несколько — альбом. Ни темпа, ни учёта: их добавляют
доставка (`send.photos`) и проверка объявления (`bot/broadcast/wizard`)."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from aiogram import Bot
from aiogram.types import InputFile, InputMediaPhoto, Message

from awgbot.bot.place import Place

ALBUM_MAX: Final = 10                       # картинок в альбоме Telegram

Photo = str | InputFile                     # номер файла Telegram или файл


def group(photos: Sequence[Photo], caption: str) -> list[InputMediaPhoto]:
    """Альбом: подпись — у первой картинки, Telegram показывает её под всем альбомом."""
    return [InputMediaPhoto(media=p, caption=caption or None) if i == 0 else InputMediaPhoto(media=p)
            for i, p in enumerate(photos)]


async def post(bot: Bot, place: Place, photos: Sequence[Photo], caption: str, *, silent: bool = False) -> list[Message]:
    """Картинки на место `place`; ответ — сообщения по порядку."""
    if len(photos) == 1:
        return [await bot.send_photo(place.chat, photos[0], message_thread_id=place.thread, caption=caption or None,
                                     disable_notification=silent)]
    return await bot.send_media_group(place.chat, list(group(photos, caption)), message_thread_id=place.thread,
                                      disable_notification=silent)


__all__ = ["ALBUM_MAX", "Photo", "group", "post"]
