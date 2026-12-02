"""hide.py — «Скрыть»: последняя кнопка уведомлений, следов события и погашенных меню, у обеих ролей.

Удаляет само сообщение, а не только клавиатуру: уведомление пропадает из чата, а не висит пустым
текстом. Удалённое — его снимки и запись прочь тем же действием (`lists/msgs/hide`). Скрыли живое
меню — указатель прочь, иначе следующий показ правил бы пустоту. Отказ удаления (старше 48 часов,
бот без прав) — молча и ничего не снимается: сообщение со ссылками на снимки осталось в чате;
ответ на нажатие — всегда, иначе спиннер.
"""
from __future__ import annotations

from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.bot import show
from awgbot.bot.callbacks import HideCB
from awgbot.bot.lists.msgs.hide import on_hidden
from awgbot.bot.store import Db


async def on_hide(cb: CallbackQuery, db: Db) -> None:
    try:
        bot, chat, mid = show.origin(cb)
        await bot.delete_message(chat_id=chat, message_id=mid)
    except Exception:                                      # noqa: BLE001 — уже удалено или нет прав
        await cb.answer()
        return
    try:
        await on_hidden(db, chat, mid)
        await show.forget_nav_if(db, chat, mid)
    except Exception:                                      # noqa: BLE001 — сообщения уже нет, ответ важнее
        pass
    await cb.answer()


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер: один и тот же в два не включить."""
    router = Router(name="hide")
    router.callback_query(HideCB.filter())(on_hide)
    return router


__all__ = ["make_router", "on_hide"]
