"""new.py — «➕ Устройство» администратора: себе (с главной и из «📱 Мои устройства») и профилю (из его карточки или списка
его устройств), и «➕ Слот и добавить», когда мест у профиля нет. Имя вводится слоем над экраном, откуда начали.

Заведение — добавочное действие под диалогом (метка — вид и профиль): второе сообщение после исполненного уходит
мимо. Исход неизвестен (`errors.unsure`) — экран-цель, прочитанный заново, с отказом: устройство, если оно заведено, в нём
видно, и ввод заново не открывается. Место заняли, пока вводилось имя, — агент отказывает (`no_seat`), у профиля — своими
словами. Слот сверх предела добавляет само заведение (`add_slot`), одним действием. Уведомление профилю о новом
устройстве и о числе мест выпускает агент.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import NO_SEAT, Device
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, ClientCB
from awgbot.bot.devices import add
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import new as kb
from awgbot.bot.keyboards.devices.terms import FROM_LIST, FROM_MAIN
from awgbot.bot.keyboards.profiles.terms import MAIN
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.profiles import card
from awgbot.bot.states import AdminAddDevice, AdminSelfAddDevice
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import creation
from awgbot.render.devices import new as words
from awgbot.render.devices import terms
from awgbot.render.profiles import terms as profile_terms

KIND_SELF: Final = "adm_dev_add_self"       # вид диалога имени своего устройства
KIND_PROFILE: Final = "adm_dev_add"         # вид диалога имени устройства профилю
SLOT: Final = "slot"                        # место добавить вместе с устройством
SEATS: Final = "seats"                      # (занято, предел) — повтору ввода


async def on_self(cb: CallbackQuery, callback_data: AdminSelfCB, state: FSMContext, who: Who, db: Db, link: Link,
                  **data: Any) -> None:
    """«➕ Устройство» себе: мест нет — всплывашка со счётом, сколько удалить; иначе имя слоем над экраном, откуда начали."""
    if who.profile is None:
        await cb.answer()
        return
    p = int(who.profile)
    seat = await add.seats(link, p)
    used, limit = int(seat.used), int(seat.limit)
    if not seat.free:
        await errors.tell(cb, creation.full(used, limit))
        return
    await state.clear()
    await dialog.opened(state, KIND_SELF, p)
    await state.set_state(AdminSelfAddDevice.name)
    await show.ask_over(cb, db, state, words.name(used, limit, friend=False),
                        common.MINE if callback_data.action == FROM_LIST else MAIN, 0, dict(data, who=who, link=link), None,
                        ctx_hide=terms.ADD, **{SEATS: (used, limit)})
    await cb.answer()


async def on_self_name(message: Message, state: FSMContext, who: Who, db: Db, link: Link, **data: Any) -> None:
    """Имя своего устройства: «✅ создано» с выдачей новым сообщением; негодное — тот же ввод с причиной; отказ — свои
    устройства с причиной."""
    p = int(who.profile or 0)
    memo = await dialog.alive(state, KIND_SELF, p)
    ctx: dict[str, Any] = dict(data, who=who, link=link)
    called, why = add.named(message.text)
    await show.keep_input(db, message)
    if why:
        used, limit = memo.get(SEATS) or (0, 0)
        await show.back_to_context(message, db, memo, fail=why, again=words.name(int(used), int(limit), friend=False),
                                   state=state, **ctx)
        return
    try:
        async with dialog.acting(state, KIND_SELF, p):
            d: Device = await add.add(link, p, called)
    except RemoteError as e:
        said = await add.refusal(link, p, e)
        await state.clear()
        await show.back_to_context(message, db, {"ctx_kind": common.MINE}, fail=said, state=state, **ctx)
        return
    await state.clear()
    if message.bot is not None:
        await tidy.cleanup_content(message.bot, db, Place.of(message))
    await show.send_menu(message, db, creation.created(d.name or called), kb.admin_created_kb(int(d.id)))


async def _ask(cb: CallbackQuery, s: card.Seen, state: FSMContext, db: Db, clock: Clock, data: dict[str, Any], *,
               slot: bool) -> None:
    await state.clear()
    await dialog.opened(state, KIND_PROFILE, s.id)
    await state.set_state(AdminAddDevice.name)
    used, limit = int(s.seat.used), int(s.seat.limit)
    await show.ask_over(cb, db, state, words.for_profile(used, limit, slot=slot), common.PROFILE, s.id, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)), ctx_hide=terms.ADD, **{SLOT: slot, SEATS: (used, limit)})


async def on_profile(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                     **data: Any) -> None:
    """«➕ Устройство» профилю: мест нет — «добавить слот?», иначе ввод имени; оба — слоем над карточкой."""
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    if s.seat.free:
        await _ask(cb, s, state, db, clock, data, slot=False)
    else:
        await state.clear()
        await show.over(cb, db, common.PROFILE, s.id, (words.full_profile(int(s.seat.used), int(s.seat.limit)), kb.slot(s.id)),
                        data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)), hide=terms.ADD)
    await cb.answer()


async def on_slot(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """«➕ Слот и добавить»: лимит поднимет само заведение — отменил ввод, лимит прежний; место уже освободилось — без
    слота."""
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await _ask(cb, s, state, db, clock, data, slot=not s.seat.free)
    await cb.answer()


async def on_profile_name(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    """Имя устройства профилю: негодное — тот же ввод с причиной; иначе карточка, устройство — в её таблице."""
    p = int((await state.get_data()).get("ctx_ref") or 0)
    memo = await dialog.alive(state, KIND_PROFILE, p)
    ctx: dict[str, Any] = dict(data, link=link, clock=clock)
    slot = bool(memo.get(SLOT))
    called, why = add.named(message.text)
    await show.keep_input(db, message)
    if why:
        used, limit = memo.get(SEATS) or (0, 0)
        await show.back_to_context(message, db, memo, fail=why, again=words.for_profile(int(used), int(limit), slot=slot),
                                   state=state, **ctx)
        return
    try:
        async with dialog.acting(state, KIND_PROFILE, p):
            await add.add(link, p, called, slot=slot)
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            await state.clear()
            await show.back_to_context(message, db, {}, fail=common.PROFILE_GONE[NO_PROFILE], state=state, **ctx)
            return
        said = words.SEAT_TAKEN if errors.why(e) == NO_SEAT else await add.refusal(link, p, e)
        await show.back_to_context(message, db, memo, fail=said, state=state, **ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=profile_terms.SEATS, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="admin.devices.new")
    router.callback_query(AdminSelfCB.filter(F.action.in_((FROM_MAIN, FROM_LIST))))(on_self)
    router.callback_query(ClientCB.filter(F.action == "add_device"))(on_profile)
    router.callback_query(ClientCB.filter(F.action == "add_device_slot"))(on_slot)
    router.message(AdminSelfAddDevice.name)(on_self_name)
    router.message(AdminAddDevice.name)(on_profile_name)
    return router


__all__ = ["make_router"]
