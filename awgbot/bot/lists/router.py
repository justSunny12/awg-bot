"""router.py — нажатие `ListCB`: снимок на месте сообщения (листание отдаёт его заново через `PageCB`) со страницы
из памяти. Роль сверяется здесь: маршрут стоит до маршрутов ролей и их фильтров не наследует. Снимка у роли нет или
вид прежний — пустой ответ нажатию, как у устаревшей кнопки."""
from __future__ import annotations

from typing import Any

from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.bot import paging, show
from awgbot.bot.callbacks import ListCB
from awgbot.bot.lists import snap
from awgbot.bot.place import Place
from awgbot.bot.store import Db


async def list_screen(cb: CallbackQuery, callback_data: ListCB, db: Db, role: str = "", **data: Any) -> None:
    d = callback_data
    if cb.message is None or not snap.known(d.kind, role):
        await cb.answer()
        return
    place = Place.of(cb.message)
    parts = await snap.render(d.key, role=role, page=paging.page_of(place, snap.SCREEN), place=place, db=db, **data)
    if parts is None:
        await cb.answer()
        return
    await show.edit_nav(cb, db, *parts)
    await cb.answer()


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер."""
    router = Router(name="lists")
    router.callback_query(ListCB.filter())(list_screen)
    return router


__all__ = ["list_screen", "make_router"]
