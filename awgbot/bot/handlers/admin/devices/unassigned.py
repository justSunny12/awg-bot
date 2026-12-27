"""unassigned.py — «📦 Без владельца» у администратора: кнопка главной, листание, кнопка уведомления о чужом
пире и вид `unassigned` реестра экранов (счётчик главной, «⬅️ Назад» карточки такого устройства).

Кнопка уведомления: уведомление теряет кнопки, экран — новым живым меню, прежний диалог закрыт (приглашение к вводу
гаснет вместе с прежним меню). Экран собирается раньше: отказ чтения оставляет уведомление с кнопкой — повтор
нажатия возможен.

Список — порядком агента (шлюзы, затем время заведения); в строке — «✳️ имя» дверью в карточку и адрес, без значка
состояния. Чего бот не решает: кто без владельца — `devices.unassigned`.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.slots import api as slots_api
from awgbot.bot import paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu, NoteCB
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.devices import unassigned as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import unassigned as words


async def parts(link: Link, place: Place | None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) устройств без владельца на запомненной странице чата."""
    got = await link.batch(link.of(devices_api.Api, "devices").unassigned.call(),
                           link.of(slots_api.Api, "slots").list.call())
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    listed: list[Device] = got[0]
    chunk, cur, total = paging.cut(listed, paging.page_of(place, kb.SCREEN))
    rows = [(kb.door(int(d.id), words.entry(d.name, d.address, keyed=d.keyed)), words.address(d.address)) for d in chunk]
    under = bar(ADMIN, "home", gateways=bool(got[1]), at_root=False)
    assert under is not None
    return words.text(steps(ADMIN), rows, kb.turns(cur, total), n=len(listed), page=(cur, total)), under


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `unassigned`: с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx.get("place"))


screens.register(common.UNASSIGNED, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, **_: Any) -> None:
    """«📦 Без владельца» и листание: список на месте сообщения и живым меню; открытый ввод закрыт — присланное позже
    переименовало бы устройство, с карточки которого ушли."""
    shown = await parts(link, show.origin(cb)[1])
    await state.clear()
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


async def on_note(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, **_: Any) -> None:
    """«📦 Без владельца» уведомления (шапка модуля)."""
    bot, place, mid = show.origin(cb)
    shown = await parts(link, place)
    await state.clear()
    await show.dim(bot, place.chat, mid)
    await cb.answer()
    await show.send_menu_to(bot, db, place, *shown)


def make_router() -> Router:
    router = Router(name="admin.devices.unassigned")
    router.callback_query(Menu.filter(F.action == kb.SCREEN))(on_menu)
    router.callback_query(NoteCB.filter(F.kind == kb.SCREEN))(on_note)
    return router


__all__ = ["make_router", "on_menu", "on_note", "parts"]
