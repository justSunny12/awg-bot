"""router.py — нажатие `ListCB`: экран вида на месте сообщения (листание отдаёт его заново через `PageCB`,
«назад» с листаемого источника — тоже). Роль сверяется здесь: маршрут стоит до маршрутов ролей и их фильтров
не наследует. Вида у роли нет — пустой ответ нажатию, как у устаревшей кнопки.

Импорт пакета видов регистрирует вид `snap`: он есть у всякого диспетчера, в который включён этот маршрут."""
from __future__ import annotations

from typing import Any

from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.bot import lists, paging, show
from awgbot.bot.callbacks import ListCB
from awgbot.bot.lists import kinds  # noqa: F401 — вид snap регистрируется импортом
from awgbot.bot.place import Place
from awgbot.bot.roles import BotRole
from awgbot.bot.store import Db


async def list_screen(cb: CallbackQuery, callback_data: ListCB, db: Db, br: BotRole, role: str = "",
                      **data: Any) -> None:
    if cb.message is None:
        await cb.answer()
        return
    d, place = callback_data, Place.of(cb.message)
    page = paging.page_of(place, lists.screen_name(d.kind), d.ref)
    parts = await lists.render(d.kind, role=role, br=br, ref=d.ref, key=d.key, new=bool(d.new), page=page,
                               place=place, db=db, **data)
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
