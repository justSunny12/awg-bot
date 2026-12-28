"""of_profile.py — «Устройства» профиля у администратора отдельным экраном: «Все устройства» карточки профиля, когда на неё
они не уместились, и листание (страница — своя у каждого профиля). «➕ Устройство» открывает слой над карточкой.

Чтение — то же, что у карточки (`card.pressed`): профиля нет — всплывашка, экран на месте.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.keyboards.devices import of_profile as kb
from awgbot.bot.middleware import ADMIN, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.render.clock import Clock
from awgbot.render.devices import of_profile as words


def parts(clock: Clock, s: card.Seen, place: Place | None, *, gateways: bool) -> screens.Parts:
    """(текст, панель) на запомненной странице чата; `gateways` — «🛰» в панели."""
    rows = card.rows(clock, s.devices, s.per_device, s.closed, s.lent)
    chunk, cur, total = paging.cut(rows, paging.page_of(place, kb.SCREEN, s.id))
    under = bar(ADMIN, "profiles", gateways=gateways, at_root=False)
    assert under is not None
    return words.page(card.above(s), chunk, kb.turns(s.id, cur, total), kb.add(s.id), used=int(s.seat.used), at=(cur, total)), under


async def on_open(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    await show.edit_nav(cb, db, *parts(clock, s, show.origin(cb)[1], gateways=gateways_of(data)))
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.of_profile")
    router.callback_query(ClientCB.filter(F.action == "devices"))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
