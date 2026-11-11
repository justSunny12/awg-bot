"""edit.py — часть пакета clients (см. __init__): имя, лимиты устройств и трафика, период вручную.

Правка условий профиля (лимиты, период) — с тумблером «уведомить пользователя»
(notify.py): уведомление уходит пользователю с кнопкой «💳 Подписка», когда тумблер
включён."""
from __future__ import annotations

from awgbot.common import config
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.util import timeutil
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.errors import error_line
from awgbot.bot.inputs import TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.handlers.common import call, edit, ask_here, back_to_context, ask_next, reask
from awgbot.bot.notifier import send_notifications
from awgbot.domain.services import BYTES_PER_GB, ServiceError
from awgbot.bot.states import EditLimit, EditName, EditPeriod, EditTrafficLimit
from awgbot.proto import events as ev
from .card import router, client_edit_parts
from .notify import client_notes, notify_on, reset_notify


# ─────────────────────────────────────────────────────────────────────────────
# Имя / лимиты / период — с возвратом в «✏️ Изменить»
# ─────────────────────────────────────────────────────────────────────────────

async def _client_or_alert(cb: CallbackQuery, services, client_id: int):
    client = await call(services.db.get_client, client_id)
    if client is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
    return client


@router.callback_query(ClientCB.filter(F.action == "edit_name"))
async def edit_name_start(cb: CallbackQuery, callback_data: ClientCB, services, state: FSMContext):
    client = await _client_or_alert(cb, services, callback_data.client_id)
    if client is None:
        return
    is_admin = client.tg_id == config.ADMIN_ID
    await state.set_state(EditName.value)
    await ask_here(cb, services, state, texts.client_name_prompt(client),
                   "cl" if is_admin else "edit", client.id, client_id=client.id)
    await cb.answer()


@router.message(EditName.value)
async def edit_name_apply(message: Message, services, state: FSMContext):
    name = (message.text or "").strip()
    await call(services.db.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, services, state, texts.NAME_EMPTY)
        return
    data = await state.get_data()
    await state.clear()
    old = await call(services.db.get_client, data.get("client_id"))
    if old is None:
        await back_to_context(message, services, {}, "admin")
        return
    await call(services.db.update_client_fields, old.id, name=name)
    await back_to_context(message, services, data, "admin", note=texts.client_name_note(old.name, name))


@router.callback_query(ClientCB.filter(F.action == "edit_limit"))
async def edit_limit_start(cb: CallbackQuery, callback_data: ClientCB, services, state: FSMContext):
    client = await _client_or_alert(cb, services, callback_data.client_id)
    if client is None:
        return
    await state.clear()
    await reset_notify(state)
    used = await call(services.db.count_devices, client.id)
    await edit(cb, texts.devs_limit_prompt(client, used), kb.devs_limit_kb(client.id))
    await cb.answer()


async def _apply_devs_limit(cb_or_msg, services, client, new_limit: int, *, via_cb: CallbackQuery | None,
                            data: dict | None = None, notify: bool = True, state: FSMContext | None = None) -> None:
    """Применить лимит устройств: без подтверждения, итог первой строкой
    «✏️ Изменить», пользователю — уведомление по тумблеру."""
    old_limit = int(client.device_limit)
    used = await call(services.set_device_limit, client.id, new_limit)
    if state is not None:
        await state.clear()          # диалог ввода закрыт записью, а не до неё
    note = texts.devs_limit_note(old_limit, new_limit, used)
    if old_limit != new_limit:
        await send_notifications(cb_or_msg.bot, client_notes(
            client, notify, texts.limit_changed_notice(old_limit, new_limit),
            kind=ev.evt_profile_terms_changed, variant="device_limit"))
    if via_cb is not None:
        from awgbot.bot import screens
        text, markup = await client_edit_parts(services, client.id)
        await edit(via_cb, screens.with_note(text, note), markup)
        await via_cb.answer()
        return
    await back_to_context(cb_or_msg, services, data or {"ctx_kind": "edit", "ctx_ref": client.id},
                          "admin", note=note)


@router.callback_query(PresetCB.filter(F.kind == "cli_devs"))
async def edit_limit_preset(cb: CallbackQuery, callback_data: PresetCB, services, state: FSMContext):
    client = await _client_or_alert(cb, services, callback_data.ref)
    if client is None:
        return
    notify = await notify_on(state)
    if callback_data.val < 0:
        await state.set_state(EditLimit.value)
        await ask_here(cb, services, state, texts.devs_limit_other_prompt(client), "edit", client.id,
                       client_id=client.id, notify=notify)
        await cb.answer()
        return
    await _apply_devs_limit(cb, services, client, int(callback_data.val), via_cb=cb, notify=notify)


@router.message(EditLimit.value)
async def edit_limit_apply(message: Message, services, state: FSMContext):
    raw = (message.text or "").strip()
    await call(services.db.add_content_msg_id, message.chat.id, message.message_id)
    limit = parse_uint(raw)
    if limit is None:
        await reask(message, services, state, texts.NUMBER_BAD_LIMIT)
        return
    data = await state.get_data()
    client = await call(services.db.get_client, data.get("client_id"))
    if client is None:
        await state.clear()
        await back_to_context(message, services, {}, "admin")
        return
    await _apply_devs_limit(message, services, client, limit, via_cb=None, data=data,
                            notify=bool(data.get("notify", True)), state=state)


@router.callback_query(ClientCB.filter(F.action == "edit_traffic"))
async def edit_client_traffic_start(cb: CallbackQuery, callback_data: ClientCB, services, state: FSMContext):
    client = await _client_or_alert(cb, services, callback_data.client_id)
    if client is None:
        return
    await state.clear()
    await reset_notify(state)
    await edit(cb, texts.traffic_limit_prompt(client), kb.traffic_limit_kb(client.id))
    await cb.answer()


async def _apply_traffic_limit(cb_or_msg, services, client, gb_value: int, *, via_cb: CallbackQuery | None,
                               data: dict | None = None, notify: bool = True, state: FSMContext | None = None) -> None:
    old_b = int(client.traffic_limit)
    new_b = gb_value * BYTES_PER_GB
    await call(services.set_client_traffic_limit, client.id, new_b)
    if state is not None:
        await state.clear()          # диалог ввода закрыт записью, а не до неё: отказ записи — повтор ввода
    note = texts.traffic_limit_note(old_b, new_b)
    if old_b != new_b:
        await send_notifications(cb_or_msg.bot, client_notes(
            client, notify, texts.traffic_limit_changed_notice(old_b, new_b),
            kind=ev.evt_profile_terms_changed, variant="traffic_limit"))
    if via_cb is not None:
        from awgbot.bot import screens
        text, markup = await client_edit_parts(services, client.id)
        await edit(via_cb, screens.with_note(text, note), markup)
        await via_cb.answer()
        return
    await back_to_context(cb_or_msg, services, data or {"ctx_kind": "edit", "ctx_ref": client.id},
                          "admin", note=note)


@router.callback_query(PresetCB.filter(F.kind == "cli_traffic"))
async def edit_traffic_preset(cb: CallbackQuery, callback_data: PresetCB, services, state: FSMContext):
    client = await _client_or_alert(cb, services, callback_data.ref)
    if client is None:
        return
    notify = await notify_on(state)
    if callback_data.val < 0:
        await state.set_state(EditTrafficLimit.value)
        await ask_here(cb, services, state, texts.traffic_limit_other_prompt(client), "edit", client.id,
                       target="client", client_id=client.id, notify=notify)
        await cb.answer()
        return
    await _apply_traffic_limit(cb, services, client, int(callback_data.val), via_cb=cb, notify=notify)


@router.message(EditTrafficLimit.value)
async def edit_traffic_apply(message: Message, services, state: FSMContext):
    """Ввод лимита профиля или устройства («✏️ Другое»)."""
    raw = (message.text or "").strip()
    await call(services.db.add_content_msg_id, message.chat.id, message.message_id)
    data = await state.get_data()
    gb_value = parse_uint(raw, 0, TRAFFIC_GB_MAX)
    if gb_value is None:
        await reask(message, services, state,
                    texts.NUMBER_BAD if data.get("target") == "device" else texts.NUMBER_BAD_TRAFFIC)
        return
    if data.get("target") == "device":
        from awgbot.bot.handlers.admin.devices import apply_device_limit_typed
        await apply_device_limit_typed(message, services, state, data, gb_value)
        return
    client = await call(services.db.get_client, data.get("client_id"))
    if client is None:
        await state.clear()
        await back_to_context(message, services, {}, "admin")
        return
    await _apply_traffic_limit(message, services, client, gb_value, via_cb=None, data=data,
                               notify=bool(data.get("notify", True)), state=state)


# ── период вручную ───────────────────────────────────────────────────────────
# Магических значений ввода нет: «➡️ Не менять» и «∞ Бессрочно» — кнопки под
# приглашением; «-» и «0» текстом принимаются молча (прежняя привычка).

@router.callback_query(ClientCB.filter(F.action == "edit_period"))
async def edit_period_start(cb: CallbackQuery, callback_data: ClientCB, services, state: FSMContext):
    client = await _client_or_alert(cb, services, callback_data.client_id)
    if client is None:
        return
    await state.set_state(EditPeriod.start)
    await state.update_data(ctx_kind="edit", ctx_ref=client.id, client_id=client.id, notify=True,
                            ask_msg=cb.message.message_id)
    await edit(cb, texts.period_start_prompt(client), kb.period_input_kb(client.id, end=False))
    await call(services.db.add_content_msg_id, cb.message.chat.id, cb.message.message_id)
    await cb.answer()


async def _period_start_chosen(message: Message, services, state: FSMContext, client, new_start,
                               via_cb: CallbackQuery | None = None) -> None:
    """Начало принято — приглашение к окончанию: на месте кнопки или новым
    сообщением после ввода."""
    await state.update_data(new_start=timeutil.to_iso(new_start))
    await state.set_state(EditPeriod.end)
    prompt, markup = texts.period_end_prompt(client), kb.period_input_kb(client.id, end=True,
                                                                          notify=await notify_on(state))
    if via_cb is not None:
        await edit(via_cb, prompt, markup)
        return
    await ask_next(message, services, state, prompt, markup)


async def _period_end_chosen(message: Message, services, state: FSMContext, client, new_end) -> None:
    data = await state.get_data()
    await state.clear()
    saved_start = data.get("new_start")
    new_start = timeutil.parse_iso(saved_start) if saved_start else None
    if new_start is None:
        await back_to_context(message, services, data, "admin", note=texts.PERIOD_NO_START)
        return
    try:
        s, e, notes = await call(services.set_subscription_dates, client.id, new_start, new_end)
    except ServiceError as ex:
        await back_to_context(message, services, data, "admin", note=error_line(ex))
        return
    # пользователю — по тумблеру: уведомления домена (истекла / продлена), а без них
    # — «Срок подписки изменён»; держателям его устройств — всегда
    await send_notifications(message.bot, client_notes(client, bool(data.get("notify", True)),
                                                       texts.period_changed_notice(e), notes,
                                                       kind=ev.evt_profile_terms_changed, variant="period"))
    await back_to_context(message, services, data, "admin", note=texts.period_changed_note(s, e))


async def _period_client(state: FSMContext, services):
    data = await state.get_data()
    return await call(services.db.get_client, data.get("client_id"))


@router.message(EditPeriod.start)
async def edit_period_start_apply(message: Message, services, state: FSMContext):
    raw = (message.text or "").strip()
    await call(services.db.add_content_msg_id, message.chat.id, message.message_id)
    client = await _period_client(state, services)
    if client is None:
        await state.clear()
        await back_to_context(message, services, {}, "admin")
        return
    if raw == "-":
        new_start = client.period_start and timeutil.parse_iso(client.period_start)
        if new_start is None:
            await reask(message, services, state, texts.PERIOD_NO_START,
                        kb.period_input_kb(client.id, end=False, notify=await notify_on(state)))
            return
    else:
        try:
            new_start = timeutil.parse_dt_sec(raw)
        except ValueError:
            await reask(message, services, state, texts.PERIOD_BAD,
                        kb.period_input_kb(client.id, end=False, notify=await notify_on(state)))
            return
    await _period_start_chosen(message, services, state, client, new_start)


@router.message(EditPeriod.end)
async def edit_period_end_apply(message: Message, services, state: FSMContext):
    raw = (message.text or "").strip()
    await call(services.db.add_content_msg_id, message.chat.id, message.message_id)
    client = await _period_client(state, services)
    if client is None:
        await state.clear()
        await back_to_context(message, services, {}, "admin")
        return
    if raw == "-":
        new_end = client.period_end and timeutil.parse_iso(client.period_end)
    elif raw == "0":
        new_end = None
    else:
        try:
            new_end = timeutil.parse_dt_sec(raw)
        except ValueError:
            await reask(message, services, state, texts.PERIOD_BAD,
                        kb.period_input_kb(client.id, end=True, notify=await notify_on(state)))
            return
    await _period_end_chosen(message, services, state, client, new_end)


@router.callback_query(ClientCB.filter(F.action.in_(("period_keep", "period_never"))))
async def edit_period_button(cb: CallbackQuery, callback_data: ClientCB, services, state: FSMContext):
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
    client = await _client_or_alert(cb, services, callback_data.client_id)
    if client is None:
        await state.clear()
        return
    if current == EditPeriod.start.state:
        new_start = client.period_start and timeutil.parse_iso(client.period_start)
        if new_start is None:
            await cb.answer(ui.toast(texts.PERIOD_NO_START), show_alert=True)
            return
        await _period_start_chosen(cb.message, services, state, client, new_start, via_cb=cb)
        await cb.answer()
        return
    if callback_data.action == "period_never":
        new_end = None
    else:
        new_end = client.period_end and timeutil.parse_iso(client.period_end)
    await cb.answer()
    await _period_end_chosen(cb.message, services, state, client, new_end)
