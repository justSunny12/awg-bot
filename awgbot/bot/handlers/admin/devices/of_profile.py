"""of_profile.py — устройства профиля у администратора отдельным экраном: «📱 Устройства: N» карточки профиля,
когда в неё они не влезли, и листание этого списка (страница — своя у каждого профиля).

Профиль, места, первая страница устройств и подписи кнопок — одной пачкой; профиля нет (и тогда, когда он пропал
между чтениями) — одна всплывашка, экран на месте. Чего бот не решает: занято и предел мест — `Seat`.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, paging, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards.devices import of_profile as kb
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import profile as profile_words
from awgbot.render.devices import of_profile as words


async def parts(link: Link, n: int, place: Place | None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) устройств профиля `n` на запомненной странице чата; профиля нет — отказ наружу."""
    devices = link.of(devices_api.Api, "devices")
    got = reads.batch_ok(await link.batch(
        link.of(users_api.Api, "users").get.call(n), devices.seats.call(n), devices.list.call(n, 0, reads.PAGE),
        devices.lent.call(n), link.of(traffic_api.Api, "traffic").of_devices.call(n),
        link.of(blocks_api.Api, "blocks").devices.call(n)), NO_PROFILE)
    p: Profile = got[0]
    seat: Seat = got[1]
    listed = await reads.devices_all(link, n, got[2])
    rows = device_row.rows(listed, got[4], got[5], got[3])
    return (words.header(profile_words.title(p.name, admin=p.admin), int(seat.used), int(seat.limit)),
            kb.of_profile(n, rows, paging.page_of(place, kb.SCREEN, n)))


async def on_open(cb: CallbackQuery, callback_data: ClientCB, db: Db, link: Link, **_: Any) -> None:
    """«📱 Устройства: N» и листание: список на месте сообщения под кнопкой."""
    try:
        shown = await parts(link, callback_data.client_id, show.origin(cb)[1])
    except RemoteError as e:
        await errors.refused(cb, e, common.PROFILE_GONE)
        return
    await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.of_profile")
    router.callback_query(ClientCB.filter(F.action == "devices"))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
