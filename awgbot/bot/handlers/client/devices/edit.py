"""edit.py — правка своего устройства пользователем: «✏️ Имя» (приглашение к новому имени на месте карточки) и
«✏️ Лимит трафика» (пресеты и своё число).

Имя и предел — перезаписи: повтор безвреден, отказ оставляет ввод живым. Ввод — диалог (метка — вид и номер
устройства): второе сообщение после исполненного уходит мимо, а «✖️ Отмена» возвращает карточку. Пресет предела —
сразу, и с кнопки прежнего экрана: он ничего не заводит. Выше предела профиля — отказ агента (`over_profile`) с его
пределом: предел профиля могли понизить, пока экран висел. Итог смены — по пределу, прочитанному до действия.
Устройство от друга правит только его владелец: отказ — словами «устройства нет», как на кнопке прежней карточки.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device, Parties
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import OVER_PROFILE, DeviceUsage
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, PresetCB
from awgbot.bot.devices import add, issue, read
from awgbot.bot.handlers.client.devices import card, common
from awgbot.bot.inputs import GB, parse_uint
from awgbot.bot.keyboards import presets
from awgbot.bot.states import EditDeviceName, EditTrafficLimit
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render.clock import Clock
from awgbot.render.devices import creation, limit as limit_words
from awgbot.render.devices import edit as words
from awgbot.render.textfmt.atoms import fail

KIND_NAME: Final = "dev_name"       # вид диалога ввода имени
KIND_LIMIT: Final = "dev_limit"     # вид диалога ввода своего числа ГБ
WAS: Final = "was"                  # имя или предел до правки — итогу
CAP: Final = "cap"                  # предел профиля-владельца, байт — переспросу


async def _own(cb: CallbackQuery, link: Link, who: Who, n: int) -> tuple[Device, DeviceUsage] | None:
    """Устройство и его расход — своё или своё переданное; иначе отказ нажатию и `None`."""
    try:
        got = await common.sides(link, n, link.of(traffic_api.Api, "traffic").of_device.call(n))
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return None
    d: Device = got[0]
    parties: Parties = got[1]
    if common.whose(who, d, parties) == "held":
        await errors.tell(cb, common.GONE[NO_DEVICE])
        return None
    return d, got[2]


def _over(e: RemoteError) -> str | None:
    """Строка «⚠️ Не больше … — лимита профиля» по отказу `over_profile`; иной отказ — `None`."""
    return fail(creation.over(int(str(e.data["limit"])))) if errors.why(e) == OVER_PROFILE else None


async def on_name(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                  **_: Any) -> None:
    """«✏️ Имя»: приглашение на месте карточки."""
    n = callback_data.device_id
    got = await _own(cb, link, who, n)
    if got is None:
        return
    name = issue.title(got[0])
    await state.clear()
    await dialog.opened(state, KIND_NAME, n)
    await state.set_state(EditDeviceName.value)
    await state.update_data({WAS: name})
    await show.ask_here(cb, db, state, words.rename_prompt(name), common.CARD, n)
    await cb.answer()


async def on_rename(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """Новое имя: пустое или длинное — переспрос; иначе карточка новым сообщением с итогом."""
    n = int((await state.get_data()).get("ctx_ref") or 0)
    await dialog.alive(state, KIND_NAME, n)
    called = await add.name(message, db)
    if called is None:
        return
    ctx = dict(data, who=who, link=link, clock=clock)
    try:
        async with dialog.acting(state, KIND_NAME, n) as opened:
            await link.of(devices_api.Api, "devices").rename(n, called)
    except RemoteError as e:
        if not read.gone(e):
            raise
        await show.gone(message, db, state, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, opened, state=state, note=words.renamed(str(opened.get(WAS) or ""), called),
                               **ctx)


async def on_traffic(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                     **_: Any) -> None:
    """«✏️ Лимит трафика»: пресеты на месте карточки."""
    n = callback_data.device_id
    got = await _own(cb, link, who, n)
    if got is None:
        return
    d, u = got
    await state.clear()
    await show.edit(cb, db, limit_words.screen(issue.title(d), int(u.limit), int(u.profile_limit)),
                    presets.device_limit_kb(n, int(u.profile_limit), DeviceCB(action="open", device_id=n)))
    await cb.answer()


async def _other(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, n: int) -> None:
    got = await _own(cb, link, who, n)
    if got is None:
        return
    u = got[1]
    await state.clear()
    await dialog.opened(state, KIND_LIMIT, n)
    await state.set_state(EditTrafficLimit.value)
    await state.update_data({WAS: int(u.limit), CAP: int(u.profile_limit)})
    await show.ask_here(cb, db, state, limit_words.prompt(int(u.profile_limit)), common.CARD, n)
    await cb.answer()


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, who: Who, db: Db, link: Link,
                    clock: Clock, **data: Any) -> None:
    """Пресет предела своего устройства — сразу, карточка на месте с итогом; «✏️ Другое» — приглашение к числу."""
    n, val = callback_data.ref, callback_data.val
    if val < 0:
        await _other(cb, state, who, db, link, n)
        return
    traffic = link.of(traffic_api.Api, "traffic")
    try:
        u: DeviceUsage = await traffic.of_device(n)
        await traffic.limit_device_put(n, Bytes(val * GB))
    except RemoteError as e:
        over = _over(e)
        if over is None:
            await read.refused(cb, e, common.REFUSED)
        else:
            await cb.answer(over, show_alert=True)
        return
    await state.clear()
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data,
                            note=limit_words.changed(int(u.limit), val * GB, int(u.profile_limit)), state=state, who=who,
                            link=link, clock=clock)


async def on_number(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """Своё число ГБ: не число или выше предела профиля — переспрос; иначе карточка новым сообщением с итогом."""
    n = int((await state.get_data()).get("ctx_ref") or 0)
    shown = await dialog.alive(state, KIND_LIMIT, n)
    await show.keep_input(db, message)
    cap = int(shown.get(CAP) or 0)
    gb = parse_uint(message.text)
    if gb is None or (cap and gb * GB > cap):
        await show.ask_tracked(message, db, fail(limit_words.BAD_NUMBER) if gb is None else fail(creation.over(cap)))
        return
    ctx = dict(data, who=who, link=link, clock=clock)
    try:
        async with dialog.acting(state, KIND_LIMIT, n) as opened:
            await link.of(traffic_api.Api, "traffic").limit_device_put(n, Bytes(gb * GB))
    except RemoteError as e:
        over = _over(e)
        if over is not None:
            await show.ask_tracked(message, db, over)
            return
        if not read.gone(e):
            raise
        await show.gone(message, db, state, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, opened, state=state,
                               note=limit_words.changed(int(opened.get(WAS) or 0), gb * GB, cap), **ctx)


def make_router() -> Router:
    router = Router(name="client.devices.edit")
    router.callback_query(DeviceCB.filter(F.action == "edit_name"))(on_name)
    router.callback_query(DeviceCB.filter(F.action == "edit_traffic"))(on_traffic)
    router.callback_query(PresetCB.filter((F.kind == presets.DEVICE) & (F.ref > 0)))(on_preset)
    router.message(EditDeviceName.value)(on_rename)
    router.message(EditTrafficLimit.value)(on_number)
    return router


__all__ = ["make_router"]
