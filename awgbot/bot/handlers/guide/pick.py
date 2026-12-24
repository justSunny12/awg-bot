"""pick.py — «📶 Получаем настройки» (вид `guide` реестра экранов, `ref` — вариант подключения): выбор устройства,
которое настраивают, и «➕ Устройство» пользователю, пока есть место.

Ряды — свои устройства пользователя без шлюзов или переданные гостю; значок — по причинам, видимым смотрящему
(`devices/read.rows`): тихая блокировка и пауза администратора на выборе не видны. Есть ли место — `devices.seats`.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.bot import media, paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.devices import add, read
from awgbot.bot.handlers.guide import common
from awgbot.bot.keyboards.guide import route
from awgbot.bot.keyboards.guide.pick import SCREEN, pick_kb
from awgbot.bot.middleware import CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.guide import pick as words

async def parts(link: Link, who: Who, place: Place | None, variant: str, *, held: bool) -> screens.Parts:
    """(текст, клавиатура) выбора; отказ чтения — наружу."""
    found = await read.stock(link, who, held=held)
    rows = await read.rows(link, who, found) if found.devices else []
    can_add = not held and who.profile is not None and bool((await add.seats(link, int(who.profile))).free)
    return (words.text(guest=held, has_devices=bool(rows), can_add=can_add),
            pick_kb(rows, variant, page=paging.page_of(place, SCREEN), can_add=can_add, guest=held))


def _view(held: bool) -> screens.Builder:
    async def build(ref: int, *, who: Who, link: Link, place: Place | None = None, **_: Any) -> screens.Parts | None:
        return await parts(link, who, place, route.variant_of(int(ref or 0)), held=held)
    return build


screens.register(common.VIEW, _view(False), role=CLIENT)
screens.register(common.VIEW, _view(True), role=INVITED)


async def on_pick(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, who: Who, db: Db, link: Link,
                  role: str = "", **_: Any) -> None:
    """Выбор на месте нажатого (и на месте картинки шага); прежний диалог закрыт."""
    try:
        shown = await parts(link, who, show.origin(cb)[1], callback_data.guide, held=common.guest(role))
    except RemoteError as e:
        await read.refused(cb, e)
        return
    await state.clear()
    await media.screen(cb, db, *shown, same=True)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="guide.pick")
    router.callback_query(GuideCB.filter(F.guide.in_(route.VARIANTS) & (F.step == 0)))(on_pick)
    return router


__all__ = ["make_router", "parts"]
