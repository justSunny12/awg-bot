"""cancel.py — «✖️ Отмена» под приглашением к вводу, у обеих ролей.

Диалог сброшен, экран-контекст (вид и `ref` из кнопки, реестр `screens`) — на месте приглашения, без сообщения-
следа; экрана нет (объект пропал, у роли такого вида нет) — главная роли. Отметки отложенного выбора (`pick`) не
применены — отмена их не теряет. Приглашение снова стало экраном: из служебных прочь, иначе уборка при возврате в
меню снесла бы живое меню.
"""
from __future__ import annotations

from typing import Any

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import screens, show
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.handlers import pick
from awgbot.bot.store import Db, content


async def on_cancel(cb: CallbackQuery, callback_data: CancelCB, state: FSMContext, db: Db, **data: Any) -> None:
    await pick.clear_keep(state)
    _, chat, mid = show.origin(cb)
    data.pop("bot", None)
    data.pop("chat_id", None)
    parts = await screens.render(callback_data.kind, callback_data.ref, chat_id=chat, state=state, db=db, **data)
    if parts is None:
        parts = await screens.render("main", chat_id=chat, db=db, **data)
    await cb.answer()
    if parts is None:
        return
    await show.edit_nav(cb, db, *parts)
    await db.run(content.remove, chat, mid)


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер: один и тот же в два не включить."""
    router = Router(name="cancel")
    router.callback_query(CancelCB.filter())(on_cancel)
    return router


__all__ = ["make_router", "on_cancel"]
