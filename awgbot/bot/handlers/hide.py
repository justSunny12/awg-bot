"""hide.py — «Скрыть»: последняя кнопка уведомлений, следов события и погашенных меню.

Удаляет само сообщение, а не только клавиатуру: уведомление пропадает из чата, а не висит пустым
текстом. Удалённое — его снимки, запись и указатель меню прочь тем же действием
(`lists/msgs/hide`). Отказ удаления (старше 48 часов) — словами, и «Скрыть» с сообщения уходит: второй раз она ответила
бы тем же. Снимки и запись остаются — сообщение со ссылками на них в чате; ответ на нажатие — всегда, иначе спиннер.
"""
from __future__ import annotations

import contextlib
from typing import Final

from aiogram import Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton

from awgbot.bot import show
from awgbot.bot.callbacks import HideCB, HideKeepCB
from awgbot.bot.keyboards.common import kept
from awgbot.bot.lists.msgs.hide import on_hidden
from awgbot.bot.store import Db
from awgbot.bot.tg import refusals
from awgbot.render import chat

_HIDE: Final = frozenset({HideCB.__prefix__, HideKeepCB.__prefix__})


def _other(button: InlineKeyboardButton) -> bool:
    """Кнопка сообщения, кроме «Скрыть»."""
    return (button.callback_data or "").split(":", 1)[0] not in _HIDE


async def on_hide(cb: CallbackQuery, db: Db) -> None:
    try:
        bot, place, mid = show.origin(cb)
        await bot.delete_message(chat_id=place.chat, message_id=mid)
    except TelegramBadRequest as e:
        if refusals.UNDELETABLE not in e.message:           # уже удалено
            await cb.answer()
            return
        await cb.answer(chat.TOO_OLD)
        with contextlib.suppress(TelegramAPIError):
            await bot.edit_message_reply_markup(chat_id=place.chat, message_id=mid,
                                                reply_markup=kept(getattr(cb.message, "reply_markup", None), _other))
        return
    except Exception:                                      # noqa: BLE001 — нет прав, нет сети: «Скрыть» остаётся
        await cb.answer()
        return
    await on_hidden(db, place.chat, mid)
    await cb.answer()


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер: один и тот же в два не включить."""
    router = Router(name="hide")
    router.callback_query(HideCB.filter())(on_hide)
    router.callback_query(HideKeepCB.filter())(on_hide)
    return router


__all__ = ["make_router", "on_hide"]
