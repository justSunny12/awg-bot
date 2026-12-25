"""add.py — «➕ Устройство» внутри гайда (только пользователь): приглашение к имени на месте выбора, заведение, затем
«📶 Настраиваем устройство» с тем же вариантом подключения.

Места нет (кнопка старого образца, место занято за время экрана) — всплывашка, сколько удалить. Приглашение — диалог
(`dialog`): два имени подряд заводят одно устройство — второе видит диалог уже взятым. Заведение — добавочное
действие: при любом отказе, который говорит общее заведение (мест нет, адреса нет, исход неизвестен), диалог закрыт и
показана главная с итогом; приглашение заново не открывается — после потерянного ответа повтор завёл бы второе
устройство, а заведённое видно в списке. Прочие отказы (не исполнено наверняка) — входу, диалог жив.

Удалось — приглашение и ввод уходят, «✅ Устройство … создано» остаётся в чате, шаг — новым живым меню.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import api as traffic_api
from awgbot.bot import dialog, errors, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.devices import add, read
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.guide import common, setup
from awgbot.bot.keyboards.guide import route
from awgbot.bot.middleware import CLIENT
from awgbot.bot.place import Place
from awgbot.bot.states import AddDeviceGuide
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import creation as words

ADD: Final = "guide.add"
VARIANT: Final = "guide"                             # вариант подключения в памяти диалога


def _own(who: Who) -> int:
    return int(who.profile or 0)


async def on_ask(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, who: Who, db: Db, link: Link,
                 **_: Any) -> None:
    profile = _own(who)
    try:
        seat = await add.seats(link, profile)
    except RemoteError as e:
        await read.refused(cb, e)
        return
    used, limit = int(seat.used), int(seat.limit)
    if not seat.free:
        await errors.tell(cb, words.full(used, limit) if limit and used >= limit else words.NO_SEAT)
        return
    await state.clear()
    await dialog.opened(state, ADD, profile)
    await state.set_state(AddDeviceGuide.name)
    await show.ask_here(cb, db, state, words.prompt(used, limit), common.VIEW, route.ref_of(callback_data.guide),
                        **{VARIANT: callback_data.guide})
    await cb.answer()


async def on_name(message: Message, state: FSMContext, who: Who, db: Db, link: Link, **data: Any) -> None:
    profile = _own(who)
    ctx = dict(data, who=who, link=link)
    called = await add.name(message, db)
    if called is None:
        return
    made: Device | None = None
    refused = ""
    async with dialog.acting(state, ADD, profile) as opened:
        within = int((await link.of(traffic_api.Api, "traffic").month(profile)).limit)
        try:
            made = await add.add(link, profile, called)
        except RemoteError as e:
            refused = await add.refusal(link, profile, e)
    await state.clear()
    if made is None:
        await show.back_to_context(message, db, {}, fail=refused, state=state, **ctx)
        return
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    variant = str(opened.get(VARIANT) or "")
    await tidy.cleanup_content(message.bot, db, Place.of(message))
    await message.answer(words.created(called, within))
    await show.send_menu(message, db, *setup.parts(made, variant if variant in route.VARIANTS else route.CONNECT,
                                                   guest=False))


def make_router() -> Router:
    router = Router(name="guide.add")
    router.message.filter(RoleFilter(CLIENT))
    router.callback_query.filter(RoleFilter(CLIENT))
    router.callback_query(GuideCB.filter(F.guide.in_(route.VARIANTS) & (F.step == -1)))(on_ask)
    router.message(AddDeviceGuide.name)(on_name)
    return router


__all__ = ["ADD", "make_router"]
