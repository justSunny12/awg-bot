"""unassigned.py — «📦 Без профиля» у администратора: кнопка главной, листание и вид `unassigned` реестра экранов
(ссылка `/start unassigned` со счётчика главной, «⬅️ Назад» карточки устройства без профиля).

Список — одним чтением, порядком агента (шлюзы, затем время заведения — как прежняя версия); кнопка — «✳️ имя ·
адрес», без значка состояния. Чего бот не решает: кто «без профиля» — `devices.unassigned`.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.bot import paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import unassigned as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render.devices import unassigned as words


async def parts(link: Link, place: Place | None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) устройств без профиля на запомненной странице чата."""
    listed: list[Device] = await link.of(devices_api.Api, "devices").unassigned()
    rows = [(int(d.id), words.entry(d.name, d.address, keyed=d.keyed)) for d in listed]
    return words.header(len(listed)), kb.unassigned(rows, paging.page_of(place, kb.SCREEN))


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `unassigned`: с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx.get("place"))


screens.register(common.UNASSIGNED, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, db: Db, link: Link, **_: Any) -> None:
    """«📦 Без профиля» и листание: список на месте сообщения и живым меню."""
    await show.edit_nav(cb, db, *await parts(link, show.origin(cb)[1]))
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.unassigned")
    router.callback_query(Menu.filter(F.action == kb.SCREEN))(on_menu)
    return router


__all__ = ["make_router", "on_menu", "parts"]
