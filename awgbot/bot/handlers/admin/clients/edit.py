"""edit.py — часть пакета clients (см. __init__): имя, лимиты устройств и трафика, период вручную —
запись после ввода и пресетов (приглашения к вводу — views.py) над клиентом агента.

Запись — операциями агента от `telegram:<номер>` под ключом события: имя (`users.name_put`), места
(`users.limit_put`), предел трафика (`traffic.limit_profile_put`), даты периода
(`subscription.dates_put`). Правка условий профиля (лимиты, период) — с тумблером «уведомить
пользователя» (notify.py): тумблер уходит в запись, и событие пользователю с кнопкой «💳 Подписка»
выпускает модуль агента, когда тумблер включён. Профиля нет между чтением и записью — записывать
некуда, итог как прежде; отказ со словами — строкой итога, без слов — наверх."""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.agent.traffic.model import ADMIN_PROFILE
from awgbot.agent.traffic.model import NO_PROFILE as NO_QUOTA
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import ask_here, ask_next, call, edit, reask
from awgbot.bot.inputs import PROFILE_NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.screens import profiles as pf
from awgbot.bot.states import EditLimit, EditName, EditPeriod, EditTrafficLimit
from awgbot.proto.errors import ApiError
from awgbot.render import timeutil
from awgbot.render.units import _BYTES_PER_GB
from .card import router
from .notify import notify_on, tells_owner

ROLE = "admin"


def _why(e: ApiError) -> object:
    return e.data.get("why") if e.name == "failed" else None


# ─────────────────────────────────────────────────────────────────────────────
# Имя / лимиты / период — с возвратом в «✏️ Изменить»
# ─────────────────────────────────────────────────────────────────────────────

async def _client_or_alert(cb: CallbackQuery, agent, number: int):
    found = await pf.profile(agent, number)
    if found is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
    return found


async def _edit_with_note(cb: CallbackQuery, agent, number: int, note: str) -> None:
    """«✏️ Изменить» на месте экрана с итогом первой строкой; профиля не стало — «профиля нет»."""
    parts = await pf.edit_screen(agent, number)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    text, markup = parts
    await edit(cb, with_note(text, note), markup)
    await cb.answer()


@router.message(EditName.value)
async def edit_name_apply(message: Message, agent, store, state: FSMContext):
    name = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, store, state, texts.NAME_EMPTY)
        return
    if len(name) > PROFILE_NAME_MAX:                  # договор длиннее не примет — переспросить словами
        await reask(message, store, state, texts.name_too_long(PROFILE_NAME_MAX))
        return
    data = await state.get_data()
    await state.clear()
    old = await pf.profile(agent, data.get("client_id"))
    if old is None:
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    try:
        await agent.users.name_put(old.id, name)
    except ApiError as e:
        if e.name != "failed":
            raise                    # профиль удалили между чтением и записью — записывать некуда, как прежде
    await bridge.back_to_context(message, store, data, ROLE, note=texts.client_name_note(old.name, name))


async def _apply_devs_limit(cb_or_msg, agent, store, found: pf.Profile, new_limit: int, *,
                            via_cb: CallbackQuery | None, data: dict | None = None, notify: bool = True,
                            state: FSMContext | None = None) -> None:
    """Применить лимит устройств: без подтверждения, итог первой строкой
    «✏️ Изменить», пользователю — событие модуля профилей по тумблеру."""
    old_limit = int(found.device_limit)
    used = int(await agent.devices.count(found.id))   # занятые — для итога, до записи
    try:
        await agent.users.limit_put(found.id, int(new_limit), notify=notify)
    except ApiError as e:
        if _why(e) != NO_PROFILE:                     # профиля нет — записывать некуда, как прежде
            raise
    if state is not None:
        await state.clear()          # диалог ввода закрыт записью, а не до неё
    note = texts.devs_limit_note(old_limit, new_limit, used)
    if via_cb is not None:
        await _edit_with_note(via_cb, agent, found.id, note)
        return
    await bridge.back_to_context(cb_or_msg, store, data or {"ctx_kind": "edit", "ctx_ref": found.id}, ROLE,
                                 note=note)


@router.callback_query(PresetCB.filter(F.kind == "cli_devs"))
async def edit_limit_preset(cb: CallbackQuery, callback_data: PresetCB, agent, store, state: FSMContext):
    found = await _client_or_alert(cb, agent, callback_data.ref)
    if found is None:
        return
    notify = await notify_on(state)
    if callback_data.val < 0:
        await state.set_state(EditLimit.value)
        await ask_here(cb, store, state, texts.devs_limit_other_prompt(found), "edit", found.id,
                       client_id=found.id, notify=notify)
        await cb.answer()
        return
    await _apply_devs_limit(cb, agent, store, found, int(callback_data.val), via_cb=cb, notify=notify)


@router.message(EditLimit.value)
async def edit_limit_apply(message: Message, agent, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    limit = parse_uint(raw)
    if limit is None:
        await reask(message, store, state, texts.NUMBER_BAD_LIMIT)
        return
    data = await state.get_data()
    found = await pf.profile(agent, data.get("client_id"))
    if found is None:
        await state.clear()
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    await _apply_devs_limit(message, agent, store, found, limit, via_cb=None, data=data,
                            notify=bool(data.get("notify", True)), state=state)


async def _apply_traffic_limit(cb_or_msg, agent, store, found: pf.Profile, gb_value: int, *,
                               via_cb: CallbackQuery | None, data: dict | None = None, notify: bool = True,
                               state: FSMContext | None = None) -> None:
    old_b = int(found.traffic_limit)
    new_b = gb_value * _BYTES_PER_GB
    # пользователю о смене предела — событием модуля трафика по тумблеру
    try:
        await agent.traffic.limit_profile_put(found.id, new_b, notify=notify)
    except ApiError as e:
        # профиля нет — некуда; профилю администратора предел не ставится — итог как прежде
        if _why(e) not in (NO_QUOTA, ADMIN_PROFILE):
            raise
    if state is not None:
        await state.clear()          # диалог ввода закрыт записью, а не до неё: отказ записи — повтор ввода
    note = texts.traffic_limit_note(old_b, new_b)
    if via_cb is not None:
        await _edit_with_note(via_cb, agent, found.id, note)
        return
    await bridge.back_to_context(cb_or_msg, store, data or {"ctx_kind": "edit", "ctx_ref": found.id}, ROLE,
                                 note=note)


@router.callback_query(PresetCB.filter(F.kind == "cli_traffic"))
async def edit_traffic_preset(cb: CallbackQuery, callback_data: PresetCB, agent, store, state: FSMContext):
    found = await _client_or_alert(cb, agent, callback_data.ref)
    if found is None:
        return
    notify = await notify_on(state)
    if callback_data.val < 0:
        await state.set_state(EditTrafficLimit.value)
        await ask_here(cb, store, state, texts.traffic_limit_other_prompt(found), "edit", found.id,
                       target="client", client_id=found.id, notify=notify)
        await cb.answer()
        return
    await _apply_traffic_limit(cb, agent, store, found, int(callback_data.val), via_cb=cb, notify=notify)


@router.message(EditTrafficLimit.value)
async def edit_traffic_apply(message: Message, agent, store, state: FSMContext):
    """Ввод лимита профиля или устройства («✏️ Другое»)."""
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    data = await state.get_data()
    gb_value = parse_uint(raw, 0, TRAFFIC_GB_MAX)
    if gb_value is None:
        await reask(message, store, state,
                    texts.NUMBER_BAD if data.get("target") == "device" else texts.NUMBER_BAD_TRAFFIC)
        return
    if data.get("target") == "device":
        from awgbot.bot.handlers.admin.devcards import apply_device_limit_typed
        await apply_device_limit_typed(message, agent, store, state, data, gb_value)
        return
    found = await pf.profile(agent, data.get("client_id"))
    if found is None:
        await state.clear()
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    await _apply_traffic_limit(message, agent, store, found, gb_value, via_cb=None, data=data,
                               notify=bool(data.get("notify", True)), state=state)


# ── период вручную ───────────────────────────────────────────────────────────
# Магических значений ввода нет: «➡️ Не менять» и «∞ Бессрочно» — кнопки под
# приглашением; «-» и «0» текстом принимаются молча (прежняя привычка).

async def _period_start_chosen(message: Message, store, state: FSMContext, found: pf.Profile, new_start,
                               via_cb: CallbackQuery | None = None) -> None:
    """Начало принято — приглашение к окончанию: на месте кнопки или новым
    сообщением после ввода."""
    await state.update_data(new_start=timeutil.to_iso(new_start))
    await state.set_state(EditPeriod.end)
    prompt, markup = texts.period_end_prompt(found), kb.period_input_kb(found.id, end=True,
                                                                         notify=await notify_on(state))
    if via_cb is not None:
        await edit(via_cb, prompt, markup)
        return
    await ask_next(message, store, state, prompt, markup)


async def _period_end_chosen(message: Message, agent, store, state: FSMContext, found: pf.Profile,
                             new_end) -> None:
    data = await state.get_data()
    await state.clear()
    saved_start = data.get("new_start")
    new_start = timeutil.parse_iso(saved_start) if saved_start else None
    if new_start is None:
        await bridge.back_to_context(message, store, data, ROLE, note=texts.PERIOD_NO_START)
        return
    # пользователю — по тумблеру: слова модуля (истекла / продлена), а без них — «Срок
    # подписки изменён»; держателям его устройств — всегда
    try:
        await agent.subscription.dates_put(found.id, timeutil.to_iso(new_start),
                                           timeutil.to_iso(new_end) if new_end else None,
                                           owner=tells_owner(found, bool(data.get("notify", True))), changed=True)
    except ApiError as ex:
        if not spoken(ex):
            raise
        await bridge.back_to_context(message, store, data, ROLE, note=error_line(ex))
        return
    await bridge.back_to_context(message, store, data, ROLE, note=texts.period_changed_note(new_start, new_end))


async def _period_client(state: FSMContext, agent):
    data = await state.get_data()
    return await pf.profile(agent, data.get("client_id"))


@router.message(EditPeriod.start)
async def edit_period_start_apply(message: Message, agent, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    found = await _period_client(state, agent)
    if found is None:
        await state.clear()
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    if raw == "-":
        new_start = found.period_start and timeutil.parse_iso(found.period_start)
        if new_start is None:
            await reask(message, store, state, texts.PERIOD_NO_START,
                        kb.period_input_kb(found.id, end=False, notify=await notify_on(state)))
            return
    else:
        try:
            new_start = timeutil.parse_dt_sec(raw)
        except ValueError:
            await reask(message, store, state, texts.PERIOD_BAD,
                        kb.period_input_kb(found.id, end=False, notify=await notify_on(state)))
            return
    await _period_start_chosen(message, store, state, found, new_start)


@router.message(EditPeriod.end)
async def edit_period_end_apply(message: Message, agent, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    found = await _period_client(state, agent)
    if found is None:
        await state.clear()
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    if raw == "-":
        new_end = found.period_end and timeutil.parse_iso(found.period_end)
    elif raw == "0":
        new_end = None
    else:
        try:
            new_end = timeutil.parse_dt_sec(raw)
        except ValueError:
            await reask(message, store, state, texts.PERIOD_BAD,
                        kb.period_input_kb(found.id, end=True, notify=await notify_on(state)))
            return
    await _period_end_chosen(message, agent, store, state, found, new_end)


@router.callback_query(ClientCB.filter(F.action.in_(("period_keep", "period_never"))))
async def edit_period_button(cb: CallbackQuery, callback_data: ClientCB, agent, store, state: FSMContext):
    """«➡️ Не менять» / «∞ Бессрочно» под приглашением даты — вместо ввода."""
    current = await state.get_state()
    if current not in (EditPeriod.start.state, EditPeriod.end.state):
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    # кнопка под приглашением другого профиля (прошлое приглашение живёт в чате до
    # конца ввода): не применять к открытому вводу чужую дату
    if int(callback_data.client_id) != int((await state.get_data()).get("client_id") or 0):
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    found = await _client_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        await state.clear()
        return
    if current == EditPeriod.start.state:
        new_start = found.period_start and timeutil.parse_iso(found.period_start)
        if new_start is None:
            await cb.answer(ui.toast(texts.PERIOD_NO_START), show_alert=True)
            return
        await _period_start_chosen(cb.message, store, state, found, new_start, via_cb=cb)
        await cb.answer()
        return
    if callback_data.action == "period_never":
        new_end = None
    else:
        new_end = found.period_end and timeutil.parse_iso(found.period_end)
    await cb.answer()
    await _period_end_chosen(cb.message, agent, store, state, found, new_end)


__all__ = ["_apply_devs_limit", "_apply_traffic_limit", "_client_or_alert", "edit_limit_apply", "edit_limit_preset",
           "edit_name_apply", "edit_period_button", "edit_period_end_apply", "edit_period_start_apply",
           "edit_traffic_apply", "edit_traffic_preset"]
