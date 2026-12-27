"""new.py — «➕ Устройство» пользователя: имя себе или другу; себе — «✅ Устройство создано» с рядом выдачи, другу —
предел трафика пресетами или своим числом, затем заведение с пределом. Шаги — слоями над экраном, откуда начали
(главная или список): негодный ввод — тот же слой с причиной, «Отмена» — этот экран без слоя; он же остаётся после
заведения другу, приглашение — под ним.

Добавление — диалог (метка — вид): открывает его «➕ Устройство», если место есть, иначе всплывашка «удали N».
Переключатель «для кого» меняет память диалога; без открытого диалога (кнопка прежнего сообщения) — добавление
начинается заново. Счёт мест и предел профиля — прочитанные на входе. Заведение — добавочное действие, только из
открытого диалога: второе имя или второй пресет второго устройства не заводят. Отказ заведения — список устройств с причиной
(`bot/devices/add`: мест не стало за время ввода — со счётом сейчас; исход неизвестен — тот же список: устройство,
если заведено, в нём видно). Другу пара «завести → выпустить код»: код не вышел — карточка нового устройства с
причиной слоем, «🔀 Передать» на ней выпустит код заново.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Seat
from awgbot.agent.identity.model import Issued
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, outcome, reads, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import CancelCB, DeviceCB, PresetCB
from awgbot.bot.devices import add, limit
from awgbot.bot.handlers.client.devices import common
from awgbot.bot.inputs import GB, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards import presets
from awgbot.bot.keyboards.devices import new as kb
from awgbot.bot.place import Place
from awgbot.bot.states import AddDevice
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import creation, limit as limit_words
from awgbot.render.devices import new as words
from awgbot.render.devices import terms

KIND: Final = "dev_add"             # вид диалога добавления
WHOM: Final = "whom"                # для кого: `FRIEND` или нет
FRIEND: Final = "friend"
BACK: Final = "back"                # откуда начато: вид реестра — `main` или список устройств
NEW_NAME: Final = "new_name"        # принятое имя устройства другу
PROFILE_CAP: Final = "profile_cap"  # предел трафика профиля, байт
USED: Final = "used"
SEATS: Final = "seats"              # предел мест; 0 — без предела
MAIN: Final = "main"


def _prompt(memo: Mapping[str, Any]) -> tuple[str, ...]:
    """Слой имени по памяти диалога: слова и переключатель «для кого»."""
    friend = memo[WHOM] == FRIEND
    return *words.name(int(memo[USED]), int(memo[SEATS]), friend=friend), kb.whom(friend=friend)


async def _ask(cb: CallbackQuery, db: Db, state: FSMContext, memo: dict[str, Any], ctx: dict[str, Any]) -> None:
    """Ввод имени слоем над экраном, откуда начали."""
    await state.set_state(AddDevice.name)
    await show.ask_over(cb, db, state, _prompt(memo), str(memo[BACK]), 0, ctx, **{**memo, "ctx_hide": terms.ADD})
    await cb.answer()


async def _open(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, back: str, ctx: dict[str, Any]) -> None:
    profile = int(who.profile or 0)
    got = reads.batch_ok(await link.batch(link.of(devices_api.Api, "devices").seats.call(profile),
                                          link.of(traffic_api.Api, "traffic").month.call(profile)), NO_PROFILE)
    seat: Seat = got[0]
    usage: Usage = got[1]
    used, seats = int(seat.used), int(seat.limit)
    if not seat.free:
        await errors.tell(cb, creation.full(used, seats) if seats and used >= seats else creation.NO_SEAT)
        return
    await state.clear()
    await dialog.opened(state, KIND)
    await _ask(cb, db, state, {WHOM: "", BACK: back, PROFILE_CAP: int(usage.limit), USED: used, SEATS: seats}, ctx)


async def on_add(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 **data: Any) -> None:
    """«➕ Устройство» главной (номер 0) или списка (номер 1)."""
    await _open(cb, state, who, db, link, common.LIST if callback_data.device_id else MAIN,
                dict(data, who=who, link=link))


async def on_toggle(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                    **data: Any) -> None:
    """«👤 Это для друга» / «📱 Это для меня»: тот же диалог другим адресатом; диалога нет — добавление заново."""
    ctx: dict[str, Any] = dict(data, who=who, link=link)
    try:
        memo = await dialog.alive(state, KIND)
    except SkipHandler:
        await _open(cb, state, who, db, link, MAIN, ctx)
        return
    keep = {k: memo[k] for k in (BACK, PROFILE_CAP, USED, SEATS)}
    await _ask(cb, db, state, {**keep, WHOM: FRIEND if callback_data.action == "add_friend" else ""}, ctx)


async def on_name(message: Message, state: FSMContext, who: Who, db: Db, link: Link, **data: Any) -> None:
    """Имя: себе — заведение и «✅ Устройство создано»; другу — выбор предела на месте ввода; не годится — тот же ввод
    с причиной."""
    memo = await dialog.alive(state, KIND)
    ctx: dict[str, Any] = dict(data, who=who, link=link)
    await show.keep_input(db, message)
    called, why = add.named(message.text)
    if why:
        await show.back_to_context(message, db, memo, fail=why, again=_prompt(memo), state=state, **ctx)
        return
    cap = int(memo.get(PROFILE_CAP) or 0)
    if memo.get(WHOM) == FRIEND:
        await state.set_state(None)
        await state.update_data({NEW_NAME: called})
        back = str(memo.get(BACK) or MAIN)
        await show.over_typed(message, db, back, 0, (words.friend_limit(called, cap),
                                                     presets.device_limit_rows(0, cap, CancelCB(kind=back))), ctx, hide=terms.ADD,
                              state=state)
        return
    profile = int(who.profile or 0)
    try:
        async with dialog.acting(state, KIND):
            d: Device = await add.add(link, profile, called)
    except RemoteError as e:
        refused = await add.refusal(link, profile, e)
        await state.clear()
        await show.back_to_context(message, db, {"ctx_kind": common.LIST}, fail=refused, state=state, **ctx)
        return
    await state.clear()
    await _clean(message, db)
    await show.send_menu(message, db, creation.created(d.name or called, cap), kb.created_kb(int(d.id)))


async def _clean(message: Message, db: Db) -> None:
    if message.bot is not None:
        await tidy.cleanup_content(message.bot, db, Place.of(message))


async def _give(state: FSMContext, link: Link, who: Who, gb: int) -> tuple[str, Device | None, Issued | None, str]:
    """Устройство другу с пределом `gb` ГБ и код передачи: (имя, устройство, код, слова отказа). Не заведено — без
    устройства с отказом; заведено, а код не вышел — с устройством без кода. Выше предела профиля — отказ наружу,
    ввод жив: предел вызывающий переспросит."""
    profile = int(who.profile or 0)
    try:
        async with dialog.acting(state, KIND) as opened:
            called = str(opened.get(NEW_NAME) or "")
            d: Device = await add.add(link, profile, called, gb * GB)
    except RemoteError as e:
        if limit.over(e) is not None:
            raise
        refused = await add.refusal(link, profile, e)
        await state.clear()
        return "", None, None, refused
    await state.clear()
    try:
        issued: Issued = await link.of(devices_api.Api, "devices").handover(int(d.id))
    except RemoteError as e:
        if (said := common.UNSENT.get(errors.why(e) or "")) is not None:
            return called, d, None, said
        kind = errors.unsure(e) or errors.kind_of(e)
        errors.note(e, kind)
        return called, d, None, errors.said(kind)
    return called, d, issued, ""


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, who: Who, db: Db, link: Link,
                    port: Any = None, **data: Any) -> None:
    """Предел нового устройства другу: пресет заводит его и выпускает приглашение; «✏️ Другое» — ввод числа слоем."""
    memo = await dialog.alive(state, KIND)
    back = str(memo.get(BACK) or MAIN)
    if callback_data.val < 0:
        await state.set_state(AddDevice.traffic)
        await show.ask_over(cb, db, state, limit_words.number(int(memo.get(PROFILE_CAP) or 0)), back, 0,
                            dict(data, who=who, link=link), ctx_hide=terms.ADD)
        await cb.answer()
        return
    try:
        called, d, issued, refused = await _give(state, link, who, callback_data.val)
    except RemoteError as e:
        if (over := limit.over(e)) is None:
            raise
        await cb.answer(over, show_alert=True)
        return
    if d is None or issued is None:
        target = (common.LIST, 0) if d is None else (common.CARD, int(d.id))
        await outcome.done_here(cb, db, target, data, fail=refused, state=state, who=who, link=link)
        return
    await outcome.done_here(cb, db, (back, 0), data, state=state, who=who, link=link)
    bot, place, _ = show.origin(cb)
    await common.invite(bot, db, place, port, called, issued)


async def on_number(message: Message, state: FSMContext, who: Who, db: Db, link: Link, port: Any = None,
                    **data: Any) -> None:
    """Своё число ГБ нового устройства другу: не число или выше предела профиля — тот же ввод с причиной; иначе
    как пресет."""
    memo = await dialog.alive(state, KIND)
    ctx: dict[str, Any] = dict(data, who=who, link=link)
    await show.keep_input(db, message)

    async def again(why: str, cap: int) -> None:
        await show.back_to_context(message, db, memo, fail=why, again=limit_words.number(cap), state=state, **ctx)
    gb = parse_uint(message.text, 0, TRAFFIC_GB_MAX)
    if gb is None:
        await again(limit_words.BAD_NUMBER, int(memo.get(PROFILE_CAP) or 0))
        return
    try:
        called, d, issued, refused = await _give(state, link, who, gb)
    except RemoteError as e:
        if (cap := limit.cap(e)) is None:
            raise
        await state.update_data({PROFILE_CAP: cap})        # предел профиля понизили, пока вводили
        await again(creation.over(cap), cap)
        return
    if d is None or issued is None:
        back = {"ctx_kind": common.LIST} if d is None else {"ctx_kind": common.CARD, "ctx_ref": int(d.id)}
        await show.back_to_context(message, db, back, fail=refused, state=state, **ctx)
        return
    await show.back_to_context(message, db, memo, state=state, **ctx)
    if message.bot is not None:
        await common.invite(message.bot, db, Place.of(message), port, called, issued)


def make_router() -> Router:
    router = Router(name="client.devices.new")
    router.callback_query(DeviceCB.filter(F.action == "add"))(on_add)
    router.callback_query(DeviceCB.filter(F.action.in_(("add_self", "add_friend"))))(on_toggle)
    router.callback_query(PresetCB.filter((F.kind == presets.DEVICE) & (F.ref == 0)))(on_preset)
    router.message(AddDevice.name)(on_name)
    router.message(AddDevice.traffic)(on_number)
    return router


__all__ = ["make_router"]
