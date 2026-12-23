"""mine.py — «📱 Мои устройства» администратора: кнопка главной, кнопка прежнего образца «свои устройства» и вид
`devices` реестра экранов («✖️ Отмена» приглашения своего устройства). Страница — `paging`.

Профиль администратора — из входа (`Who.profile`): его заводит шаг старта, читать его отдельно не нужно. Места,
первая страница устройств и подписи кнопок — одной пачкой; остальные страницы — курсором. Чего бот не решает: можно ли
добавить ещё устройство — `Seat.free` (кнопки «➕ Устройство» нет, когда места нет); на связи ли устройство и чем
закрыто — ответы агента.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, Menu
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards.devices import mine as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render.devices import mine as words


async def parts(link: Link, profile: int, place: Place | None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) своих устройств администратора (`profile` — его профиль) на запомненной странице чата."""
    devices = link.of(devices_api.Api, "devices")
    got = reads.batch_ok(await link.batch(
        devices.seats.call(profile), devices.list.call(profile, 0, reads.PAGE), devices.lent.call(profile),
        link.of(traffic_api.Api, "traffic").of_devices.call(profile),
        link.of(blocks_api.Api, "blocks").devices.call(profile)), NO_PROFILE)
    seat: Seat = got[0]
    listed = await reads.devices_all(link, profile, got[1])
    rows = device_row.rows(listed, got[3], got[4], got[2])
    return (words.header_admin(len(listed), int(seat.limit)),
            kb.mine_admin(rows, paging.page_of(place, kb.SCREEN), can_add=seat.free))


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `devices`: профиля у администратора нет — экрана нет (вызывающий покажет главную)."""
    who: Who | None = ctx.get("who")
    if who is None or who.profile is None:
        return None
    return await parts(ctx["link"], int(who.profile), ctx.get("place"))


screens.register(common.MINE, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, who: Who, **_: Any) -> None:
    """«📱 Мои устройства», листание и кнопка прежнего образца: диалог сброшен, список на месте сообщения."""
    await state.clear()
    if who.profile is not None:
        await show.edit(cb, db, *await parts(link, int(who.profile), show.origin(cb)[1]))
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.mine")
    router.callback_query(Menu.filter(F.action == kb.SCREEN))(on_open)
    router.callback_query(AdminSelfCB.filter(F.action == "devices"))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
