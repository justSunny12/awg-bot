"""devices.py — часть пакета client (см. __init__): «📱 Устройства», выдача, карточка устройства и её
действия (имя, лимит трафика, передача другу, перевыдача приглашения) — над клиентом агента.

Чтения — пачкой экрана (bot/screens/devices), действия — операциями агента под ключом нажатия.
Права на устройство решает агент: чужое и несуществующее для экрана одно — «устройства нет».
Отказ действия со словами — словами реестра отказов (bot/texts/refusals); без слов — наверх, как
прежде. Переход на экраны, которые ещё строит прежний слой (главная), — мостом реестра экранов
(bot/screens/bridge).
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts, ui
from awgbot.bot.callbacks import DeviceCB, Menu, PresetCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.filters import RoleFilter
from awgbot.bot.inputs import DEVICE_NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.handlers.common import (
    ask_here, call, content_finisher, drop_message, edit, reask, send_device_config)
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.screens import devices as dv
from awgbot.bot.states import EditDeviceName, EditTrafficLimit
from awgbot.proto.errors import ApiError
from awgbot.render.textfmt.base import _BYTES_PER_GB
from .main import router

ROLE = "client"
# отказы выдачи конфига, которые человек слышит строкой «Не удалось получить настройки: …»
_ISSUE_REFUSED = frozenset({"no_device", "gateway", "later", "no_key"})


# ── список ───────────────────────────────────────────────────────────────────

@router.callback_query(Menu.filter(F.action == "devices"))
async def menu_devices(cb: CallbackQuery, agent, who):
    parts = await dv.list_screen(agent, who, cb.message.chat.id)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


async def _issuable(agent, who) -> list:
    """Свои и удерживаемые устройства, которым можно выдать ссылку."""
    profile = dv.profile_of(who)
    if profile is None:
        return []
    found = await dv.listing(agent, profile)
    return kb.issuable(found.own + found.held)


@router.callback_query(Menu.filter(F.action.in_(kb.GEN_ACTIONS)))
async def menu_gen_pick(cb: CallbackQuery, callback_data: Menu, agent, who, store):
    """Выдача с главной: одно устройство — сразу, несколько — выбор."""
    devices = await _issuable(agent, who)
    if not devices:
        await cb.answer(ui.Toast.add_device_first, show_alert=True)
        return
    if len(devices) == 1:
        await _issue(cb, agent, store, devices[0], kb.gen_kind(callback_data.action))
        return
    await edit(cb, kb.PICK_DEVICE_PROMPT[callback_data.action],
               kb.pick_device(devices, callback_data.action, render=cb.data,
                              page=paging.page_of(cb.message.chat.id, "pick")))
    await cb.answer()


def _issue_refused(e: ApiError) -> bool:
    """Отказ выдачи, о котором говорят строкой под главной: устройства нет, шлюз, ключа нет,
    гостевой экземпляр; служба хоста не ответила — «сервер не отвечает»."""
    return e.name == "unavailable" or (e.name == "failed" and e.data.get("why") in _ISSUE_REFUSED)


async def _issue(cb: CallbackQuery, agent, store, dev, kind: str) -> None:
    """Выдать ссылку/QR/файл одним сообщением с пояснением и «⬅️ В меню»."""
    if not dev.is_managed:
        await edit(cb, texts.unmanaged_device_dialog(dev.name), kb.unmanaged_device_dialog(dev.id))
        await cb.answer()
        return
    await drop_message(cb, store)                    # меню не должно висеть над ссылкой
    try:
        cfg = await agent.configs.of_device(dev.id)
        await send_device_config(cb.message, store, dev, kind, finisher=kb.to_menu(),
                                 config={"vpn": cfg.vpn, "conf": cfg.conf})
    except ApiError as e:
        if not _issue_refused(e):
            raise
        await cb.message.answer(texts.issue_failed(e))
        await bridge.show_main(cb.message, store, ROLE)
    await cb.answer()


# ── устройство ───────────────────────────────────────────────────────────────

@router.callback_query(DeviceCB.filter(F.action == "open"))
async def device_open(cb: CallbackQuery, callback_data: DeviceCB, agent, who, state: FSMContext):
    await state.clear()
    parts = await dv.card_screen(agent, who, callback_data.device_id)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


@router.callback_query(DeviceCB.filter(F.action == "edit_name"))
async def client_device_edit_name_start(cb: CallbackQuery, callback_data: DeviceCB,
                                        agent, who, store, state: FSMContext):
    """Переименование СВОЕГО устройства — приглашение на месте карточки."""
    dev = await dv.mine(agent, who, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await state.set_state(EditDeviceName.value)
    await ask_here(cb, store, state, texts.device_name_prompt(dev.name), "dev", dev.id, device_id=dev.id)
    await cb.answer()


@router.message(EditDeviceName.value)
async def client_device_edit_name_apply(message: Message, agent, who, store, state: FSMContext):
    name = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, store, state, texts.NAME_EMPTY)
        return
    if len(name) > DEVICE_NAME_MAX:                   # договор длиннее не примет — переспросить словами
        await reask(message, store, state, texts.name_too_long(DEVICE_NAME_MAX))
        return
    data = await state.get_data()
    await state.clear()
    dev = await dv.mine(agent, who, data.get("device_id"))
    if dev is None:                     # перепроверка владения на применении
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    old_name = dev.name
    try:
        await agent.devices.rename(dev.id, name)
    except ApiError as e:
        if not spoken(e):
            raise
        await bridge.back_to_context(message, store, data, ROLE, note=error_line(e))
        return
    await bridge.back_to_context(message, store, data, ROLE, note=texts.name_note(old_name, name))


@router.callback_query(DeviceCB.filter(F.action == "connect_menu"))
async def device_connect_menu(cb: CallbackQuery, callback_data: DeviceCB, agent, who):
    """Кнопка старого образца «Данные для подключения» → карточка с рядом выдачи."""
    parts = await dv.card_screen(agent, who, callback_data.device_id)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


@router.callback_query(DeviceCB.filter(F.action == "edit_traffic"))
async def client_edit_device_traffic(cb: CallbackQuery, callback_data: DeviceCB, agent, who, state: FSMContext):
    """Лимит СВОЕГО устройства (включая переданные — они его): пресеты не выше
    лимита профиля на месте карточки."""
    found = await dv.own(agent, who, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await state.clear()
    dev, plimit = found.device, found.owner_limit
    await edit(cb, texts.device_limit_prompt(dev.name, plimit, int(dev.traffic_limit)),
               kb.client_device_limit_kb(dev.id, plimit, DeviceCB(action="open", device_id=dev.id)))
    await cb.answer()


async def _put_limit(agent, found: dv.Card, gb_value: int) -> tuple[str, bool]:
    """Лимит трафика устройства: не выше лимита профиля. (итог, применено)."""
    plimit = found.owner_limit
    if plimit and gb_value * _BYTES_PER_GB > plimit:
        return texts.device_limit_over(plimit), False
    old_b = int(found.device.traffic_limit)
    new_b = gb_value * _BYTES_PER_GB
    try:
        await agent.traffic.limit_device_put(found.device.id, new_b)
    except ApiError as e:
        if not dv.gone(e):                           # устройства уже нет — ничего, как прежде
            raise
    return texts.limit_note(old_b, new_b, plimit), True


async def _apply_device_limit(cb: CallbackQuery, agent, who, found: dv.Card, gb_value: int) -> None:
    note, ok = await _put_limit(agent, found, gb_value)
    if not ok:
        await cb.answer(note, show_alert=True)
        return
    parts = await dv.card_screen(agent, who, found.device.id)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    text, markup = parts
    await edit(cb, with_note(text, note), markup)
    await cb.answer()


@router.callback_query(PresetCB.filter((F.kind == "devlimit") & (F.ref > 0)))
async def device_limit_preset(cb: CallbackQuery, callback_data: PresetCB, agent, who, store,
                              state: FSMContext):
    """Пресет лимита существующего устройства; «✏️ Другое» — ввод на месте."""
    found = await dv.own(agent, who, callback_data.ref)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    if callback_data.val < 0:
        await state.set_state(EditTrafficLimit.value)
        await ask_here(cb, store, state, texts.device_limit_other_prompt(found.owner_limit), "dev", found.device.id,
                       dev_ref=found.device.id)
        await cb.answer()
        return
    await _apply_device_limit(cb, agent, who, found, int(callback_data.val))


@router.message(EditTrafficLimit.value, RoleFilter("client"))
async def client_edit_traffic_apply(message: Message, agent, who, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    gb_value = parse_uint(raw, 0, TRAFFIC_GB_MAX)
    if gb_value is None:
        await reask(message, store, state, texts.NUMBER_BAD)
        return
    data = await state.get_data()
    ref = data.get("dev_ref")
    found = await dv.own(agent, who, ref) if ref else None
    if found is None:
        await state.clear()
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    note, ok = await _put_limit(agent, found, gb_value)
    if not ok:
        await reask(message, store, state, note)
        return
    await state.clear()
    await bridge.back_to_context(message, store, data, ROLE, note=note)


# ── передача другу ───────────────────────────────────────────────────────────

@router.callback_query(DeviceCB.filter(F.action == "transfer"))
async def device_transfer_ask(cb: CallbackQuery, callback_data: DeviceCB, agent, who):
    dev = await dv.mine(agent, who, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await edit(cb, texts.transfer_ask(dev.name), kb.confirm_transfer(dev.id))
    await cb.answer()


async def _send_invite(message: Message, store, name: str, code: str) -> None:
    """Приглашение другу: сообщение с кнопками «📤 Отправить» и «📋
    Скопировать», под ним — пояснение с «⬅️ В меню»."""
    bot = (await message.bot.me()).username
    plain = texts.friend_invite_plain(name, code, bot)
    link = f"https://t.me/{bot}?start={code}"
    sent = await message.answer(texts.friend_invite_message(name, code, bot),
                                reply_markup=kb.invite_kb(plain, link))
    await call(store.add_content_msg_id, sent.chat.id, sent.message_id)
    await content_finisher(message, store, texts.finish_friend_invite(name), ROLE)


async def _hand_over(cb: CallbackQuery, agent, who, store, device: int, again: bool) -> None:
    """Код передачи (again — перевыпуск ждущего) и приглашение другу вместо меню."""
    dev = await dv.mine(agent, who, device)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    try:
        issued = await (agent.devices.handover_regenerate(dev.id) if again else agent.devices.handover(dev.id))
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await drop_message(cb, store)
    await _send_invite(cb.message, store, dev.name, issued.code)
    await cb.answer()


@router.callback_query(DeviceCB.filter(F.action == "transfer_yes"))
async def device_transfer_do(cb: CallbackQuery, callback_data: DeviceCB, agent, who, store):
    await _hand_over(cb, agent, who, store, callback_data.device_id, again=False)


@router.callback_query(DeviceCB.filter(F.action == "reinvite"))
async def device_reinvite(cb: CallbackQuery, callback_data: DeviceCB, agent, who, store):
    await _hand_over(cb, agent, who, store, callback_data.device_id, again=True)


@router.callback_query(DeviceCB.filter(F.action.in_(kb.GEN_ACTIONS)))
async def device_gen(cb: CallbackQuery, callback_data: DeviceCB, agent, store):
    """Выдача по устройству — один обработчик на три вида. Своё или удерживаемое."""
    dev = await dv.device(agent, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await _issue(cb, agent, store, dv.view(dev), kb.gen_kind(callback_data.action))
