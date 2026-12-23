"""hide.py — «Скрыть»: последняя кнопка уведомлений, следов события и погашенных меню.

Удаляет само сообщение, а не только клавиатуру: уведомление пропадает из чата, а не висит пустым
текстом. Удалённое — его снимки, запись и указатель меню прочь тем же действием
(`lists/msgs/hide`). Отказ удаления (старше 48 часов,
бот без прав) — молча и ничего не снимается: сообщение со ссылками на снимки осталось в чате;
ответ на нажатие — всегда, иначе спиннер.
"""
from __future__ import annotations

from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.bot import show
from awgbot.bot.callbacks import HideCB, HideKeepCB
from awgbot.bot.lists.msgs.hide import on_hidden
from awgbot.bot.store import Db


async def on_hide(cb: CallbackQuery, db: Db) -> None:
    try:
        bot, place, mid = show.origin(cb)
        await bot.delete_message(chat_id=place.chat, message_id=mid)
    except Exception:                                      # noqa: BLE001 — уже удалено или нет прав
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
