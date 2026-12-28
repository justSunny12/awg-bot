"""edit.py — правка устройства администратором, слоями над карточкой: «✏️ Имя» и «лимит» трафика (пресеты и своё число).

Слой — диалог (`bot/dialog.py`, метка — вид и номер устройства): пресет закрытого или чужого слоя — устаревший, двойное
касание и второе сообщение пишут один раз. Имя и предел — перезаписи, повтор безвреден: отказ оставляет слой живым.
Прежний предел и предел профиля слой помнит с открытия — между нажатием и действием агента не читают. Выше предела
профиля — отказ агента (`over_profile`) с его нынешним пределом; местная сверка — только форма числа и потолок опечатки.
Итог — новое значение на карточке, пресету — ещё и всплывашкой. Устройства не стало — причина на главной.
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
from awgbot.bot import dialog, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, PresetCB
from awgbot.bot.devices import add, card, limit, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.inputs import GB, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards import presets
from awgbot.bot.keyboards.devices.terms import cancel
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.states import EditDeviceName, EditTrafficLimit
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render.clock import Clock
from awgbot.render.devices import creation, terms
from awgbot.render.devices import edit as words
from awgbot.render.devices import limit as limit_words

KIND_NAME: Final = "adm_dev_name"   # вид диалога ввода имени
KIND_LIMIT: Final = "adm_dev_limit"  # вид диалога предела: пресеты и своё число
WAS: Final = "was"                  # имя или свой предел (байт) с открытия слоя
CAP: Final = "cap"                  # предел профиля-владельца, байт


async def _asked(state: FSMContext) -> int:
    """Устройство открытого ввода. Читается до первого ожидания обработчика: второе сообщение, пришедшее вместе с первым,
    иначе нашло бы данные уже стёртыми."""
    return int((await state.get_data()).get("ctx_ref") or 0)


async def _lost(message: Message, db: Db, state: FSMContext, e: RemoteError, ctx: dict[str, Any]) -> None:
    """Отказ записи после ввода: устройства не стало — ввод закрыт, причина на главной; иной — наружу, ввод жив."""
    if not read.gone(e):
        raise e
    await state.clear()
    await show.back_to_context(message, db, {}, fail=read.GONE[NO_DEVICE], state=state, **ctx)


# ── имя ──────────────────────────────────────────────────────────────────────

async def on_name(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    s = await card.pressed(cb, link, who, callback_data.device_id)
    if s is None:
        return
    await state.clear()
    await dialog.opened(state, KIND_NAME, s.id)
    await state.set_state(EditDeviceName.value)
    await show.ask_over(cb, db, state, words.rename(s.name), common.CARD, s.id, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)), **{WAS: s.name})
    await cb.answer()


async def on_rename(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Новое имя видно на карточке само — в пути и в шапке."""
    n = await _asked(state)
    memo = await dialog.alive(state, KIND_NAME, n)
    ctx: dict[str, Any] = dict(data, link=link)
    await show.keep_input(db, message)
    called, why = add.named(message.text)
    if why:
        await show.back_to_context(message, db, memo, fail=why, again=words.rename(str(memo.get(WAS) or "")), state=state, **ctx)
        return
    try:
        async with dialog.acting(state, KIND_NAME, n):
            await link.of(devices_api.Api, "devices").rename(n, called)
    except RemoteError as e:
        await _lost(message, db, state, e, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, state=state, **ctx)


# ── лимит трафика ────────────────────────────────────────────────────────────

async def on_traffic(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                     clock: Clock, **data: Any) -> None:
    """«лимит» у расхода: пресеты."""
    s = await card.pressed(cb, link, who, callback_data.device_id)
    if s is None:
        return
    own, cap = int(s.usage.limit), int(s.usage.profile_limit)
    await state.clear()
    await dialog.opened(state, KIND_LIMIT, s.id)
    await state.update_data({WAS: own, CAP: cap})
    await show.over(cb, db, common.CARD, s.id, (limit_words.pick(own, cap), presets.device_limit_rows(
        s.id, cap, cancel(s.id)[1])), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def _other(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, n: int,
                 data: dict[str, Any]) -> None:
    """«✏️ Другое»: ввод числа на месте выбора."""
    s = await card.pressed(cb, link, who, n)
    if s is None:
        return
    await dialog.alive(state, KIND_LIMIT, n)
    await state.set_state(EditTrafficLimit.value)
    own, cap = int(s.usage.limit), int(s.usage.profile_limit)
    await show.ask_over(cb, db, state, limit_words.number_now(own, cap), common.CARD, n, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)),
                        **{WAS: own, CAP: cap})
    await cb.answer()


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, who: Who, db: Db, link: Link,
                    clock: Clock, **data: Any) -> None:
    n, val = callback_data.ref, callback_data.val
    if val < 0:
        await _other(cb, state, who, db, link, clock, n, data)
        return
    try:
        async with dialog.acting(state, KIND_LIMIT, n) as opened:
            await link.of(traffic_api.Api, "traffic").limit_device_put(n, Bytes(val * GB))
    except RemoteError as e:
        over = limit.over(e)
        if over is None:
            await read.refused(cb, e, common.REFUSED)
        else:
            await cb.answer(over, show_alert=True)
        return
    await state.clear()
    said = limit_words.changed_toast(int(opened.get(WAS) or 0), val * GB, int(opened.get(CAP) or 0))
    await outcome.done_here(cb, db, (common.CARD, n), data, toast=said, mark=terms.USED, trace=said, state=state, who=who,
                            link=link, clock=clock)


async def on_number(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Своё число ГБ. Тот же шаг диалога бывает у предела профиля: чужой диалог уходит дальше."""
    n = await _asked(state)
    memo = await dialog.alive(state, KIND_LIMIT, n)
    ctx: dict[str, Any] = dict(data, link=link)
    await show.keep_input(db, message)

    async def again(why: str, cap: int) -> None:
        await show.back_to_context(message, db, memo, fail=why, again=limit_words.number_now(int(memo.get(WAS) or 0), cap),
                                   state=state, **ctx)
    gb = parse_uint((message.text or "").strip(), 0, TRAFFIC_GB_MAX)
    if gb is None:
        await again(limit_words.BAD_NUMBER, int(memo.get(CAP) or 0))
        return
    try:
        async with dialog.acting(state, KIND_LIMIT, n):
            await link.of(traffic_api.Api, "traffic").limit_device_put(n, Bytes(gb * GB))
    except RemoteError as e:
        cap = limit.cap(e)
        if cap is None:
            await _lost(message, db, state, e, ctx)
            return
        await state.update_data({CAP: cap})                 # предел профиля понизили, пока вводили
        await again(creation.over(cap), cap)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=terms.USED, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="admin.devices.edit")
    router.callback_query(DeviceCB.filter(F.action == "edit_name"))(on_name)
    router.callback_query(DeviceCB.filter(F.action == "edit_traffic"))(on_traffic)
    router.callback_query(PresetCB.filter((F.kind == presets.DEVICE) & (F.ref > 0)))(on_preset)
    router.message(EditDeviceName.value)(on_rename)
    router.message(EditTrafficLimit.value)(on_number)
    return router


__all__ = ["make_router"]
