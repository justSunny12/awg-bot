"""card.py — карточка устройства у администратора (вид `dev` реестра): нажатие на устройство в любом списке, кнопка
прежнего образца «Данные для подключения», ссылка `/start dev-<n>` (и с меткой «-n»), «Отмена» слоёв над ней. Чтения и
склейка — `bot/devices/card`.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.devices import card, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock

OPEN = ("open", "connect_menu")     # нажатие в списке и «Данные для подключения» прежнего образца


async def _screen(ref: int, *, who: Who, link: Link, clock: Clock, arrows: bool = False,
                  gateways: bool = False, **_: Any) -> screens.Parts | None:
    """Вид `dev`: устройства нет — экрана нет (вызывающий покажет главную)."""
    try:
        return card.parts(clock, await card.seen(link, who, ref), arrows=arrows, gateways=gateways)
    except RemoteError as e:
        if read.gone(e):
            return None
        raise


screens.register(common.CARD, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, arrows: bool = False, gateways: bool = False, **_: Any) -> None:
    """Карточка на месте сообщения, прежний диалог закрыт; устройства нет — всплывашка, сообщение на месте."""
    s = await card.pressed(cb, link, who, callback_data.device_id)
    if s is None:
        return
    await state.clear()
    await show.edit(cb, db, *card.parts(clock, s, arrows=arrows, gateways=gateways))
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.card")
    router.callback_query(DeviceCB.filter(F.action.in_(OPEN)))(on_open)
    return router


__all__ = ["make_router"]
