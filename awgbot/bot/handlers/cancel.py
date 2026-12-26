"""cancel.py — «✖️ Отмена» под приглашением к вводу.

Диалог сброшен (у экрана-черновика — только шаг ввода: введённое раньше остаётся, `dialog.DRAFT`), экран-контекст (вид
и `ref` из кнопки, реестр `screens`) — на месте приглашения, без сообщения-следа; экрана нет (объект пропал, у роли такого вида нет) — главная роли. Приглашение снова стало экраном: из служебных прочь, иначе уборка при возврате в
меню снесла бы живое меню.
"""
from __future__ import annotations

from typing import Any

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import dialog, screens, show
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.store import Db, content


async def on_cancel(cb: CallbackQuery, callback_data: CancelCB, state: FSMContext, db: Db, **data: Any) -> None:
    if (await state.get_data()).get(dialog.DRAFT) == callback_data.kind:
        await state.set_state(None)
    else:
        await state.clear()
    _, place, mid = show.origin(cb)
    parts = await screens.render(callback_data.kind, callback_data.ref, data, place=place, state=state, db=db)
    if parts is None:
        parts = await screens.render("main", 0, data, place=place, db=db)
    await cb.answer()
    if parts is None:
        return
    await show.edit_nav(cb, db, *parts)
    await db.run(content.remove, place.chat, mid)


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер: один и тот же в два не включить."""
    router = Router(name="cancel")
    router.callback_query(CancelCB.filter())(on_cancel)
    return router


__all__ = ["make_router", "on_cancel"]
