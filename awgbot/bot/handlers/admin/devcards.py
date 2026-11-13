"""devcards.py — устройства глазами администратора над клиентом агента: «📱 Мои устройства» и выдача
своим, устройства профиля и вопрос «как назвать» нового, карточка любого устройства и её действия
(имя, лимит трафика пресетами, вопрос переноса, вопрос удаления).

Чтения — пачкой экрана (bot/screens/admdevices), действия — операциями агента под ключом нажатия.
Отказ действия со словами — словами реестра отказов (bot/texts/refusals); без слов — наверх, как
прежде. Что ещё строит прежний слой, — мостом реестра экранов (bot/screens/bridge): карточка
устройства-шлюза (карточка слота), главная после неудачной выдачи и экран после ввода.

Новое устройство профилю и место под него, перенос и удаление — в handlers/admin/devacts.py, тоже
над агентом. Свой роутер — сразу за его роутером (порядок проверки фильтров прежний: обработчики не
пересекаются).
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts, ui
from awgbot.bot.callbacks import ClientCB, DelDeviceCB, DeviceCB, Menu, PresetCB, ReassignCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import (
    ask_here, call, drop_message, edit, reask, send_device_config)
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.screens import admdevices as adm
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.screens import devices as dv
from awgbot.bot.states import AdminAddDevice, EditDeviceName, EditTrafficLimit
from awgbot.proto.errors import ApiError

router = Router(name="admin.devcards")
ROLE = "admin"


async def _bot(event: CallbackQuery | Message) -> str:
    """Имя бота для ссылок на профили в текстах."""
    return (await event.bot.me()).username or ""


# ─────────────────────────────────────────────────────────────────────────────
# Мои устройства (администратор — такой же пользователь VPN)
# ─────────────────────────────────────────────────────────────────────────────

async def _own(cb: CallbackQuery, agent, who) -> int | None:
    profile = await adm.own_profile(agent, who)
    if profile is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
    return profile


@router.callback_query(Menu.filter(F.action.in_(kb.GEN_ACTIONS)))
async def admin_menu_gen_pick(cb: CallbackQuery, callback_data: Menu, agent, who, store):
    """Выдача с главной администратора — своим устройствам: одно — сразу, несколько — выбор
    (кнопки ведут в admin_dev_gen)."""
    profile = await _own(cb, agent, who)
    if profile is None:
        return
    devices = kb.issuable((await dv.listing(agent, profile)).own)
    if not devices:
        await cb.answer(ui.Toast.add_device_first, show_alert=True)
        return
    if len(devices) == 1:
        await admin_dev_gen(cb, DeviceCB(action=callback_data.action, device_id=devices[0].id), agent, store)
        return
    await edit(cb, kb.PICK_DEVICE_PROMPT[callback_data.action],
               kb.pick_device(devices, callback_data.action, render=cb.data,
                              page=paging.page_of(cb.message.chat.id, "pick")))
    await cb.answer()


@router.callback_query(Menu.filter(F.action == "devices"))
async def admin_menu_devices(cb: CallbackQuery, agent, who, state: FSMContext):
    await state.clear()
    profile = await _own(cb, agent, who)
    if profile is None:
        return
    await edit(cb, *await adm.own_parts(agent, profile, cb.message.chat.id))
    await cb.answer()


# ─────────────────────────────────────────────────────────────────────────────
# Устройство профилю: одно имя, лимит — в карточке
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(ClientCB.filter(F.action == "add_device"))
async def admin_add_device_start(cb: CallbackQuery, callback_data: ClientCB, agent, store, state: FSMContext):
    found = await adm.seats(agent, callback_data.client_id)
    if found is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    used, limit, prof = found
    client = adm.owner_of(prof)
    if limit != 0 and used >= limit:              # 0 = безлимит
        # как при переносе: предложить слот, а не отказать
        await edit(cb, texts.reassign_slot_ask(client, await _bot(cb), used=used), kb.add_device_addslot(client.id))
        await cb.answer()
        return
    await state.set_state(AdminAddDevice.name)
    # без места: отметка «с местом» от брошенного диалога «➕ Слот и добавить» сюда не переходит
    await ask_here(cb, store, state, texts.add_device_prompt_admin(client, used, limit),
                   "cl", client.id, client_id=client.id, add_slot=False)
    await cb.answer()


# ─────────────────────────────────────────────────────────────────────────────
# Карточка устройства, выдача
# ─────────────────────────────────────────────────────────────────────────────

async def card_screen(cb: CallbackQuery, agent, device: int, *, chat_id: int | None = None):
    """(текст, клавиатура) карточки устройства; шлюз — карточка слота прежним слоем (`chat_id` —
    открыли нажатием в этом чате: «Назад» из карточки слота помнит «📱 Мои устройства»). Нет — `None`."""
    found = await adm.card(agent, device)
    if found is None:
        return None
    if not found.gateway:
        return adm.card_parts(found, await _bot(cb))
    # пометку «открыта из своих устройств» ставит прежняя сборка карточки слота (только при слоте)
    return await bridge.render(cb.message, "gwdev" if chat_id is not None else "dev", device, role=ROLE)


@router.callback_query(DeviceCB.filter(F.action == "open"))
async def admin_device_open(cb: CallbackQuery, callback_data: DeviceCB, agent, state: FSMContext):
    await state.clear()
    parts = await card_screen(cb, agent, callback_data.device_id, chat_id=cb.message.chat.id)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


@router.callback_query(DeviceCB.filter(F.action == "connect_menu"))
async def admin_device_connect_menu(cb: CallbackQuery, callback_data: DeviceCB, agent, state: FSMContext):
    """Кнопка старого образца — карточка с рядом выдачи."""
    await admin_device_open(cb, callback_data, agent, state)


@router.callback_query(DeviceCB.filter(F.action.in_(kb.GEN_ACTIONS)))
async def admin_dev_gen(cb: CallbackQuery, callback_data: DeviceCB, agent, store):
    """Ссылка / QR / файл любого устройства — одним сообщением с «⬅️ В меню»."""
    dev = await dv.device(agent, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    if not dev.keyed:
        await edit(cb, texts.unmanaged_device_dialog(dev.name), kb.unmanaged_device_dialog(dev.id))
        await cb.answer()
        return
    await drop_message(cb, store)
    try:
        cfg = await agent.configs.of_device(dev.id)
        await send_device_config(cb.message, store, dv.view(dev), kb.gen_kind(callback_data.action),
                                 finisher=kb.to_menu(), config={"vpn": cfg.vpn, "conf": cfg.conf})
    except ApiError as e:                            # служба хоста не ответила — меню всё равно нужно
        if not dv.issue_refused(e):
            raise
        await cb.message.answer(texts.issue_failed(e))
        await bridge.show_main(cb.message, store, ROLE)
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "devices"))
async def admin_client_devices(cb: CallbackQuery, callback_data: ClientCB, agent):
    """Устройства профиля отдельным экраном — когда в карточку не влезли."""
    parts = await adm.profile_parts(agent, callback_data.client_id, cb.message.chat.id)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


# ─────────────────────────────────────────────────────────────────────────────
# Имя и лимит устройства
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(DeviceCB.filter(F.action == "edit_name"))
async def device_edit_name_start(cb: CallbackQuery, callback_data: DeviceCB, agent, store, state: FSMContext):
    dev = await dv.device(agent, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await state.set_state(EditDeviceName.value)
    await ask_here(cb, store, state, texts.device_name_prompt(dev.name), "dev", dev.id, device_id=dev.id)
    await cb.answer()


@router.message(EditDeviceName.value)
async def device_edit_name_apply(message: Message, agent, store, state: FSMContext):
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
    old_dev = await dv.device(agent, data.get("device_id"))
    if old_dev is None:
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    try:
        await agent.devices.rename(old_dev.id, name)
    except ApiError as e:
        if not spoken(e):
            raise
        await bridge.back_to_context(message, store, data, ROLE, note=error_line(e))
        return
    await bridge.back_to_context(message, store, data, ROLE, note=texts.name_note(old_dev.name, name))


@router.callback_query(DeviceCB.filter(F.action == "edit_traffic"))
async def edit_device_traffic_start(cb: CallbackQuery, callback_data: DeviceCB, agent, state: FSMContext):
    found = await dv.card(agent, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await state.clear()
    dev, plimit = found.device, found.owner_limit
    await edit(cb, texts.device_limit_prompt(dev.name, plimit, int(dev.traffic_limit)),
               kb.device_limit_kb(dev.id, plimit, DeviceCB(action="open", device_id=dev.id)))
    await cb.answer()


@router.callback_query(PresetCB.filter(F.kind == "devlimit"))
async def device_limit_preset(cb: CallbackQuery, callback_data: PresetCB, agent, store, state: FSMContext):
    """Пресет лимита устройства; «✏️ Другое» — ввод на месте (приёмник — admin/clients/edit.py)."""
    found = await dv.card(agent, callback_data.ref)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    dev = found.device
    if callback_data.val < 0:
        await state.set_state(EditTrafficLimit.value)
        await ask_here(cb, store, state,
                       texts.device_limit_other_prompt(found.owner_limit, dev.name, int(dev.traffic_limit)),
                       "dev", dev.id, target="device", dev_ref=dev.id)
        await cb.answer()
        return
    note, ok = await dv.put_limit(agent, found, int(callback_data.val))
    if not ok:
        await cb.answer(note, show_alert=True)
        return
    parts = await card_screen(cb, agent, dev.id)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    text, markup = parts
    await edit(cb, with_note(text, note), markup)
    await cb.answer()


async def apply_device_limit_typed(message: Message, agent, store, state: FSMContext, data: dict,
                                   gb_value: int) -> None:
    """Ввод «✏️ Другое» для лимита устройства — для приёмника над агентом (тот же итог, что у
    приёмника прежнего слоя в handlers/admin/devices.py)."""
    found = await dv.card(agent, data.get("dev_ref"))
    if found is None:
        await state.clear()
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    note, ok = await dv.put_limit(agent, found, gb_value)
    if not ok:
        await reask(message, store, state, note)
        return
    await state.clear()
    await bridge.back_to_context(message, store, data, ROLE, note=note)


# ─────────────────────────────────────────────────────────────────────────────
# Перенос в другой профиль: вопрос и «нет» на «добавить слот?»
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(DeviceCB.filter(F.action == "reassign"))
async def device_reassign_start(cb: CallbackQuery, callback_data: DeviceCB, agent):
    found = await adm.side(agent, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    clients = await adm.targets(agent, found.device.client_id)
    if not clients:
        await cb.answer("Нет других профилей", show_alert=True)
        return
    owner = None if found.owner.is_service else found.owner
    await edit(cb, texts.reassign_ask(found.device, owner, await _bot(cb)),
               kb.reassign_targets(found.device.id, clients,
                                   page=paging.page_of(cb.message.chat.id, "reassign", found.device.id)))
    await cb.answer()


@router.callback_query(ReassignCB.filter(F.stage == "slot_no"))
async def device_reassign_slot_no(cb: CallbackQuery, callback_data: ReassignCB, agent, state: FSMContext):
    await admin_device_open(cb, DeviceCB(action="open", device_id=callback_data.device_id), agent, state)


# ─────────────────────────────────────────────────────────────────────────────
# Удаление: вопрос (само удаление — в handlers/admin/devacts.py)
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(DelDeviceCB.filter(F.stage == "ask"))
async def admin_del_ask(cb: CallbackQuery, callback_data: DelDeviceCB, agent):
    found = await adm.side(agent, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    owner = found.owner
    only = not owner.is_service and found.used <= 1   # у устройств без профиля владельца-человека нет
    await edit(cb, texts.admin_device_delete_ask(found.device, owner, only=only, bot_username=await _bot(cb)),
               kb.confirm_delete_device(found.device.id))
    await cb.answer()
