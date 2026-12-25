"""add.py — «➕ Устройство» внутри гайда (только пользователь): имя слоем над выбором устройства, заведение, затем
«📶 Настраиваем устройство» на том же месте с тем же вариантом подключения; что устройство создано, говорит его имя в
заголовке шага.

Места нет (кнопка старого образца, место занято за время экрана) — всплывашка, сколько удалить. Ввод — диалог
(`dialog`): два имени подряд заводят одно устройство — второе видит диалог уже взятым; негодное имя — тот же слой с
причиной. Заведение — добавочное действие: при любом отказе, который говорит общее заведение (мест нет, адреса нет,
исход неизвестен), диалог закрыт и показан список устройств с причиной; ввод заново не открывается — после потерянного
ответа повтор завёл бы второе устройство, а заведённое видно в списке. Прочие отказы (не исполнено наверняка) — входу,
диалог жив.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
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
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import creation as words
from awgbot.render.devices import new as new_words

ADD: Final = "guide.add"


def _own(who: Who) -> int:
    return int(who.profile or 0)


async def on_ask(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, who: Who, db: Db, link: Link,
                 **data: Any) -> None:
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
    await show.ask_over(cb, db, state, new_words.name(used, limit, friend=False), common.VIEW,
                        route.ref_of(callback_data.guide), dict(data, who=who, link=link),
                        guide=callback_data.guide, used=used, seats=limit)
    await cb.answer()


async def on_name(message: Message, state: FSMContext, who: Who, db: Db, link: Link, **data: Any) -> None:
    profile = _own(who)
    ctx = dict(data, who=who, link=link)
    memo = await dialog.alive(state, ADD, profile)
    await show.keep_input(db, message)
    called, why = add.named(message.text)
    if why:
        await show.back_to_context(message, db, memo, fail=why, state=state, again=new_words.name(
            int(memo["used"]), int(memo["seats"]), friend=False), **ctx)
        return
    made: Device | None = None
    refused = ""
    async with dialog.acting(state, ADD, profile):
        try:
            made = await add.add(link, profile, called)
        except RemoteError as e:
            refused = await add.refusal(link, profile, e)
    await state.clear()
    if made is None:
        await show.back_to_context(message, db, {"ctx_kind": common.DEVICES}, fail=refused, state=state, **ctx)
        return
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    place = Place.of(message)
    await tidy.cleanup_content(message.bot, db, place, keep=await db.run(nav.live, place))
    await show.show_parts(message, db, *setup.parts(made, str(memo["guide"]), guest=False))


def make_router() -> Router:
    router = Router(name="guide.add")
    router.message.filter(RoleFilter(CLIENT))
    router.callback_query.filter(RoleFilter(CLIENT))
    router.callback_query(GuideCB.filter(F.guide.in_(route.VARIANTS) & (F.step == -1)))(on_ask)
    router.message(AddDeviceGuide.name)(on_name)
    return router


__all__ = ["ADD", "make_router"]
