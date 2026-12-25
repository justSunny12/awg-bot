"""new.py — «➕ Устройство» администратора: себе (из «📱 Мои устройства») и профилю (из его карточки или списка
его устройств), и «➕ Слот и добавить», когда мест у профиля нет.

Заведение — добавочное действие под диалогом (метка — вид и профиль): второе сообщение после исполненного уходит
мимо. Исход неизвестен (`errors.unsure`) — экран-цель, прочитанный заново, с этой строкой: устройство, если оно
заведено, в нём видно, и диалог заново не открывается. Место заняли, пока вводилось имя, — агент отказывает
(`no_seat`), у профиля — своими словами. «➕ Слот и добавить» поднимает предел и спрашивает имя — два обновления:
место — по местам, прочитанным заново в том же нажатии (уже свободно — без подъёма), взятом до первого ожидания —
второе касание молчит. Уведомление профилю о новом устройстве и о числе мест выпускает агент.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_SEAT, Device, Seat
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, links, reads, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, ClientCB
from awgbot.bot.devices import add
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import new as kb
from awgbot.bot.place import Place
from awgbot.bot.states import AdminAddDevice, AdminSelfAddDevice
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import creation, terms
from awgbot.render.devices import new as words
from awgbot.render.textfmt.atoms import fail
from awgbot.render.textfmt.base import profile_link

KIND_SELF: Final = "adm_dev_add_self"       # вид диалога имени своего устройства
KIND_PROFILE: Final = "adm_dev_add"         # вид диалога имени устройства профилю
WHO: Final = "who"                          # профиль ссылкой (HTML) — итогу


async def on_self(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, **_: Any) -> None:
    """«➕ Устройство» себе: мест нет — всплывашка со счётом, сколько удалить; иначе приглашение к имени."""
    if who.profile is None:
        await cb.answer()
        return
    p = int(who.profile)
    seat = await add.seats(link, p)
    if not seat.free:
        await errors.tell(cb, creation.full(int(seat.used), int(seat.limit)))
        return
    await state.clear()
    await dialog.opened(state, KIND_SELF, p)
    await state.set_state(AdminSelfAddDevice.name)
    await show.ask_here(cb, db, state, creation.prompt(int(seat.used), int(seat.limit)), common.MINE, 0)
    await cb.answer()


async def on_self_name(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                       **data: Any) -> None:
    """Имя своего устройства: «✅ создано» с выдачей новым сообщением; отказ — свои устройства с итогом."""
    p = int(who.profile or 0)
    opened = await dialog.alive(state, KIND_SELF, p)
    called = await add.name(message, db)
    if called is None:
        return
    try:
        async with dialog.acting(state, KIND_SELF, p):
            d: Device = await add.add(link, p, called)
    except RemoteError as e:
        line = fail(await add.refusal(link, p, e))
        await state.clear()
        await show.back_to_context(message, db, opened, state=state, note=line, who=who, link=link, clock=clock, **data)
        return
    await state.clear()
    if message.bot is not None:
        await tidy.cleanup_content(message.bot, db, Place.of(message))
    await show.send_menu(message, db, creation.created(d.name or called), kb.admin_created_kb(int(d.id)))


async def _ask(cb: CallbackQuery, state: FSMContext, db: Db, port: Any, prof: Profile, used: int, limit: int) -> None:
    p = int(prof.id)
    await state.clear()
    await dialog.opened(state, KIND_PROFILE, p)
    await state.set_state(AdminAddDevice.name)
    await state.update_data({WHO: profile_link(prof.name, p, links.bot_name(port), admin=prof.admin)})
    await show.ask_here(cb, db, state, words.profile_prompt(prof.name, used, limit), common.PROFILE, p)


async def _read(link: Link, p: int) -> tuple[Profile, Seat]:
    got = reads.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(p),
                                          link.of(devices_api.Api, "devices").seats.call(p)), NO_PROFILE)
    return got[0], got[1]


async def on_profile(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                     port: Any = None, **_: Any) -> None:
    """«➕ Устройство» профилю: мест нет — «добавить слот?», иначе приглашение к имени."""
    p = callback_data.client_id
    try:
        prof, seat = await _read(link, p)
    except RemoteError as e:
        await errors.refused(cb, e, common.PROFILE_GONE)
        return
    if seat.free:
        await _ask(cb, state, db, port, prof, int(seat.used), int(seat.limit))
    else:
        await state.clear()
        who_html = profile_link(prof.name, p, links.bot_name(port), admin=prof.admin)
        await show.edit(cb, db, terms.slot_full(who_html, int(seat.used), int(seat.limit)), kb.slot_kb(p))
    await cb.answer()


async def on_slot(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                  port: Any = None, **_: Any) -> None:
    """«➕ Слот и добавить»: мест всё ещё нет — предел на одно место выше занятого; затем приглашение к имени."""
    p = callback_data.client_id
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            prof, seat = await _read(link, p)
            used, limit = int(seat.used), int(seat.limit)
            if not seat.free:
                limit = used + 1
                await link.of(users_api.Api, "users").limit_put(p, limit, True)
    except dialog.Taken:
        await cb.answer()
        return
    except RemoteError as e:
        await errors.refused(cb, e, common.PROFILE_GONE)
        return
    await _ask(cb, state, db, port, prof, used, limit)
    await cb.answer()


async def on_profile_name(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                          **data: Any) -> None:
    """Имя устройства профилю: карточка профиля новым сообщением с итогом."""
    p = int((await state.get_data()).get("ctx_ref") or 0)
    opened = await dialog.alive(state, KIND_PROFILE, p)
    called = await add.name(message, db)
    if called is None:
        return
    try:
        async with dialog.acting(state, KIND_PROFILE, p):
            d: Device = await add.add(link, p, called)
    except RemoteError as e:
        line = fail(words.SEAT_TAKEN if errors.why(e) == NO_SEAT else await add.refusal(link, p, e))
        await state.clear()
        await show.back_to_context(message, db, opened, state=state, note=line, who=who, link=link, clock=clock, **data)
        return
    await state.clear()
    await show.back_to_context(message, db, opened, state=state, who=who, link=link, clock=clock,
                               note=words.created_for(d.name or called, str(opened.get(WHO) or "")), **data)


def make_router() -> Router:
    router = Router(name="admin.devices.new")
    router.callback_query(AdminSelfCB.filter(F.action == "add"))(on_self)
    router.callback_query(ClientCB.filter(F.action == "add_device"))(on_profile)
    router.callback_query(ClientCB.filter(F.action == "add_device_slot"))(on_slot)
    router.message(AdminSelfAddDevice.name)(on_self_name)
    router.message(AdminAddDevice.name)(on_profile_name)
    return router


__all__ = ["make_router"]
