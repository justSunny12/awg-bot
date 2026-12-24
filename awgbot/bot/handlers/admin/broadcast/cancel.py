"""cancel.py — отмена объявления на любом шаге: черновик закрыт, служебные (приглашения, ввод, превью с альбомом) прочь,
главная на месте нажатого.

Альбом-превью уходит вместе со служебными: оставить его после отмены — оставить в чате запись, неотличимую от
разосланной. Сброс диалога — смысл отмены: без него передумавший на шаге ввода остался бы в черновике, и следующее
его сообщение стало бы текстом объявления.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import show, tidy
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.handlers.admin.broadcast import common
from awgbot.bot.store import Db


async def on_cancel(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    bot, place, mid = show.origin(cb)
    common.cancel_render(place.chat)
    await state.clear()
    await tidy.cleanup_content(bot, db, place, keep=mid)
    shown = await common.main(data, place, db=db)
    if shown is not None:
        await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.broadcast.cancel")
    router.callback_query(BroadcastCB.filter(F.action == "cancel"))(on_cancel)
    return router


__all__ = ["make_router"]
