"""media.py — экраны с картинкой: шаг гайда со скриншотом, объявление с картинками.

Картинка — номер файла Telegram (строка) или файл с диска. Текст экрана с картинкой — подпись к ней: предел — 1024 знака
вместо 4096. Картинку Telegram ставит правкой и на место картинки, и на место текста; обратно, картинку на текст, правка
не меняет — и отвергнутая правка, и этот случай кончаются новым сообщением, а прежнее удаляется. Новое — раньше
удаления: сорвалась отправка — человек остаётся с прежними кнопками, а не без меню.

Живым меню становится присланное (`store.nav`), иначе следующее меню убирало бы удалённое, а это осталось бы с кнопками.
"""
from __future__ import annotations

from collections.abc import Sequence

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message

from awgbot.bot import show
from awgbot.bot.place import Place
from awgbot.bot.store import Db, content, nav
from awgbot.bot.tg import body, pictures
from awgbot.bot.tg.pictures import Photo


async def screen(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None,
                 photo: Photo | None = None, *, same: bool = False) -> Message | None:
    """Экран на месте нажатого: с картинкой (`photo`, текст — подпись) или без неё. Ответ — сообщение с картинкой: по
    нему раздел узнаёт номер файла Telegram, чтобы не загружать его второй раз; `None` — картинки нет или экран уже
    такой. `same` — шаг того же экрана: выданное над ним остаётся (гайд целиком — один экран)."""
    bot, place, mid = show.origin(cb)
    pressed = cb.message
    if photo is None:
        if not (isinstance(pressed, Message) and pressed.photo):
            await show.edit_nav(cb, db, text, markup, same=same)
            return None
        sent = await body.send(bot, place, text, markup)
        await _replace(bot, db, place, mid, sent, same)
        return None
    try:
        answer = await bot.edit_message_media(InputMediaPhoto(media=photo, caption=text), chat_id=place.chat,
                                              message_id=mid, reply_markup=markup)
    except TelegramBadRequest as e:
        if show.NOT_MODIFIED not in str(e):
            sent = await bot.send_photo(place.chat, photo, message_thread_id=place.thread, caption=text,
                                        reply_markup=markup)
            await _replace(bot, db, place, mid, sent, same)
            return sent
        answer = True
    await _live(bot, db, place, mid, same=same)
    return answer if isinstance(answer, Message) else None


async def _live(bot: Bot, db: Db, place: Place, mid: int, was: int | None = None, *, same: bool) -> None:
    """Живое меню — `mid`; прежнее, если это не оно и не `was` (его убирает вызывающий), уходит, а с ним — выданное выше."""
    prev = await db.run(nav.touch, place, mid)
    if prev is not None and prev not in (mid, was):
        await show.leave(bot, db, place, prev)
    if not same:
        await show.sweep_keys(bot, db, place, mid)


async def _replace(bot: Bot, db: Db, place: Place, was: int, sent: Message, same: bool) -> None:
    """Присланное — на место нажатого `was`: оно живое, нажатое удалено, а удалить нельзя — погашено."""
    await _live(bot, db, place, sent.message_id, was, same=same)
    await show.drop(bot, db, place.chat, was)


async def album(message: Message, db: Db, photos: Sequence[Photo], caption: str) -> list[Message]:
    """Картинки на место входящего — служебными: уходят уборкой при возврате в меню или следующем превью."""
    bot, place = message.bot, Place.of(message)
    if bot is None:
        raise RuntimeError("message is not bound to a bot")
    sent = await pictures.post(bot, place, photos, caption)
    for one in sent:
        await db.run(content.add, place, one.message_id)
    return sent


__all__ = ["album", "screen"]
