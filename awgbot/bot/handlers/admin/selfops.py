"""
handlers/admin/selfops.py — личный VPN администратора (AdminSelfCB) над клиентом агента: своё
устройство (только имя) и выдача с выбором устройства.

Свой профиль администратора — из ответа «кто я» (bot/screens/admdevices); новое устройство —
операция агента под ключом нажатия: SSH к хосту и записи резолвера для него ставит сама операция.
Отказ со словами — словами реестра отказов, строкой над «📱 Мои устройства».
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts, ui
from awgbot.bot.callbacks import AdminSelfCB, Menu
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import ask_here, call, cleanup_content, edit, reask, send_menu
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.screens import admdevices as adm
from awgbot.bot.screens import bridge
from awgbot.bot.screens import devices as dv
from awgbot.bot.states import AdminSelfAddDevice
from awgbot.proto.errors import ApiError

router = Router(name="admin.selfops")


@router.callback_query(AdminSelfCB.filter(F.action == "devices"))
async def self_devices(cb: CallbackQuery, agent, who, state: FSMContext):
    from awgbot.bot.handlers.admin.devcards import admin_menu_devices
    await admin_menu_devices(cb, agent, who, state)


@router.callback_query(AdminSelfCB.filter(F.action.in_(kb.GEN_ACTIONS)))
async def self_gen_pick(cb: CallbackQuery, callback_data: AdminSelfCB, agent, who):
    """Кнопка старого образца — выбор своего устройства под выдачу."""
    profile = await adm.own_profile(agent, who)
    devices = kb.issuable((await dv.listing(agent, profile)).own) if profile is not None else []
    if not devices:
        await cb.answer(ui.Toast.add_device_first, show_alert=True)
        return
    await edit(cb, kb.PICK_DEVICE_PROMPT[callback_data.action],
               kb.pick_device(devices, callback_data.action, render=cb.data,
                              back_cb=Menu(action="devices").pack(),
                              page=paging.page_of(cb.message.chat.id, "pick")))
    await cb.answer()


@router.callback_query(AdminSelfCB.filter(F.action == "add"))
async def self_add_start(cb: CallbackQuery, agent, who, store, state: FSMContext):
    profile = await adm.own_profile(agent, who)
    found = await adm.seats(agent, profile) if profile is not None else None
    if found is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    used, limit, _prof = found
    if limit != 0 and used >= limit:              # у профиля админа лимита нет; страховка
        await cb.answer(texts.limit_reached_line(used, limit), show_alert=True)
        return
    await state.set_state(AdminSelfAddDevice.name)
    await ask_here(cb, store, state, texts.add_device_prompt(used, limit, for_friend=False), "devices")
    await cb.answer()


@router.message(AdminSelfAddDevice.name)
async def self_add_name(message: Message, agent, who, store, state: FSMContext):
    name = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, store, state, texts.NAME_EMPTY)
        return
    if len(name) > DEVICE_NAME_MAX:                   # договор длиннее не примет — переспросить словами
        await reask(message, store, state, texts.name_too_long(DEVICE_NAME_MAX))
        return
    await state.clear()
    back = {"ctx_kind": "devices"}
    profile = await adm.own_profile(agent, who)
    if profile is None:
        await bridge.back_to_context(message, store, back, "admin")
        return
    try:
        created = await agent.devices.add(profile, name)
    except ApiError as e:
        if not spoken(e):
            raise
        await bridge.back_to_context(message, store, back, "admin", note=error_line(e))
        return
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, texts.device_created(name, 0), kb.device_created_kb(created.id, help=False))
