"""edit.py — правка своего устройства пользователем, слоями над карточкой: «✏️ Имя» и «лимит» трафика (пресеты и своё
число).

Имя и предел — перезаписи: повтор безвреден, отказ оставляет ввод живым. Ввод — диалог (метка — вид и номер
устройства): второе сообщение после исполненного уходит мимо. Пресет предела —
сразу, и с кнопки прежнего экрана: он ничего не заводит. Выше предела профиля — отказ агента (`over_profile`) с его
пределом: предел профиля могли понизить, пока экран висел. Итог — новое значение в строке карточки; пресету —
ещё и всплывашкой, по пределу, прочитанному до действия. Устройства не стало — причина на списке.
Устройство от друга правит только его владелец: отказ — словами «устройства нет», как на кнопке прежней карточки.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, PresetCB
from awgbot.bot.devices import add, issue, limit, read
from awgbot.bot.handlers.client.devices import card, common
from awgbot.bot.inputs import GB, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards import presets
from awgbot.bot.states import EditDeviceName, EditTrafficLimit
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render.clock import Clock
from awgbot.render.devices import creation, terms
from awgbot.render.devices import limit as limit_words
from awgbot.render.devices import edit as words

KIND_NAME: Final = "dev_name"       # вид диалога ввода имени
KIND_LIMIT: Final = "dev_limit"     # вид диалога ввода своего числа ГБ
WAS: Final = "was"                  # имя до правки — повтору ввода
CAP: Final = "cap"                  # предел профиля-владельца, байт — повтору ввода; выше ли число, решает агент


async def _own(cb: CallbackQuery, link: Link, who: Who, n: int) -> common.Seen | None:
    """Устройство — своё или своё переданное; иначе отказ нажатию и `None`."""
    try:
        s = await common.seen(link, who, n)
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return None
    if s.whose == "held":
        await errors.tell(cb, common.GONE[NO_DEVICE])
        return None
    return s


async def _lost(message: Message, db: Db, state: FSMContext, ctx: dict[str, Any]) -> None:
    """Устройство пропало, пока вводили: ввод закрыт, причина — слоем на списке."""
    await state.clear()
    await show.back_to_context(message, db, {"ctx_kind": common.LIST}, fail=common.GONE[NO_DEVICE], state=state, **ctx)


async def on_name(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, **data: Any) -> None:
    """«✏️ Имя»: ввод слоем над карточкой."""
    n = callback_data.device_id
    s = await _own(cb, link, who, n)
    if s is None:
        return
    name = issue.title(s.device)
    await state.clear()
    await dialog.opened(state, KIND_NAME, n)
    await state.set_state(EditDeviceName.value)
    await show.ask_over(cb, db, state, words.rename(name), common.CARD, n, data, await card.parts(link, clock, who, n, s), **{WAS: name})
    await cb.answer()


async def on_rename(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """Новое имя: не годится — тот же ввод с причиной; иначе карточка, новое имя — в пути и в строке состояния."""
    n = int((await state.get_data()).get("ctx_ref") or 0)
    memo = await dialog.alive(state, KIND_NAME, n)
    ctx: dict[str, Any] = dict(data, who=who, link=link, clock=clock)
    await show.keep_input(db, message)
    called, why = add.named(message.text)
    if why:
        await show.back_to_context(message, db, memo, fail=why, again=words.rename(str(memo.get(WAS) or "")), state=state, **ctx)
        return
    try:
        async with dialog.acting(state, KIND_NAME, n) as opened:
            await link.of(devices_api.Api, "devices").rename(n, called)
    except RemoteError as e:
        if not read.gone(e):
            raise
        await _lost(message, db, state, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, opened, state=state, **ctx)


async def on_traffic(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                     clock: Clock, **data: Any) -> None:
    """«лимит»: пресеты слоем над карточкой."""
    n = callback_data.device_id
    s = await _own(cb, link, who, n)
    if s is None:
        return
    await state.clear()
    cap = int(s.usage.profile_limit)
    await show.over(cb, db, common.CARD, n, (limit_words.pick(int(s.usage.limit), cap),
                                             presets.device_limit_rows(n, cap, common.cancel(n))), data,
                    host=await card.parts(link, clock, who, n, s))
    await cb.answer()


async def _other(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, n: int,
                 data: dict[str, Any]) -> None:
    s = await _own(cb, link, who, n)
    if s is None:
        return
    await state.clear()
    await dialog.opened(state, KIND_LIMIT, n)
    await state.set_state(EditTrafficLimit.value)
    cap = int(s.usage.profile_limit)
    await show.ask_over(cb, db, state, limit_words.number(cap), common.CARD, n, data, await card.parts(link, clock, who, n, s), **{CAP: cap})
    await cb.answer()


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, who: Who, db: Db, link: Link,
                    clock: Clock, **data: Any) -> None:
    """Пресет предела своего устройства — сразу, карточка на месте и всплывашка; «✏️ Другое» — ввод числа."""
    n, val = callback_data.ref, callback_data.val
    if val < 0:
        await _other(cb, state, who, db, link, clock, n, data)
        return
    traffic = link.of(traffic_api.Api, "traffic")
    try:
        u: DeviceUsage = await traffic.of_device(n)
        await traffic.limit_device_put(n, Bytes(val * GB))
    except RemoteError as e:
        over = limit.over(e)
        if over is None:
            await read.refused(cb, e, common.REFUSED)
        else:
            await cb.answer(over, show_alert=True)
        return
    await state.clear()
    said = limit_words.changed_toast(int(u.limit), val * GB, int(u.profile_limit))
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data, toast=said, mark=terms.USED,
                            trace=said, state=state, who=who, link=link, clock=clock)


async def on_number(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """Своё число ГБ: не число или выше предела профиля — тот же ввод с причиной; иначе карточка с новым пределом."""
    n = int((await state.get_data()).get("ctx_ref") or 0)
    memo = await dialog.alive(state, KIND_LIMIT, n)
    ctx: dict[str, Any] = dict(data, who=who, link=link, clock=clock)
    await show.keep_input(db, message)

    async def again(why: str, cap: int) -> None:
        await show.back_to_context(message, db, memo, fail=why, again=limit_words.number(cap), state=state, **ctx)
    gb = parse_uint(message.text, 0, TRAFFIC_GB_MAX)
    if gb is None:
        await again(limit_words.BAD_NUMBER, int(memo.get(CAP) or 0))
        return
    try:
        async with dialog.acting(state, KIND_LIMIT, n) as opened:
            await link.of(traffic_api.Api, "traffic").limit_device_put(n, Bytes(gb * GB))
    except RemoteError as e:
        cap = limit.cap(e)
        if cap is not None:                                # предел профиля понизили, пока вводили
            await state.update_data({CAP: cap})
            await again(creation.over(cap), cap)
            return
        if not read.gone(e):
            raise
        await _lost(message, db, state, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, opened, mark=terms.USED, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="client.devices.edit")
    router.callback_query(DeviceCB.filter(F.action == "edit_name"))(on_name)
    router.callback_query(DeviceCB.filter(F.action == "edit_traffic"))(on_traffic)
    router.callback_query(PresetCB.filter((F.kind == presets.DEVICE) & (F.ref > 0)))(on_preset)
    router.message(EditDeviceName.value)(on_rename)
    router.message(EditTrafficLimit.value)(on_number)
    return router


__all__ = ["make_router"]
