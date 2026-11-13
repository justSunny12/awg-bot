"""add.py — часть пакета client (см. __init__), которую ещё ведёт прежний слой: удаление устройства.

Удаление идёт через общий модуль устройств (handlers/devcore, handlers/common) и говорит держателю
переданного устройства — оба ещё на прежнем слое. Добавление устройства — adding.py над агентом.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot import screens
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.bot.notifier import notify_one
from awgbot.bot.handlers.common import call, edit, mine_or_held, remove_device_and_notify
from awgbot.domain.services import ServiceError
from awgbot.bot.handlers import devcore
from .main import router, main_payload
from .menu import devices_payload


# ── удаление ─────────────────────────────────────────────────────────────────

async def _show_delete_prompt(cb, services, client, dev):
    """Четыре вопроса: своё / единственное / переданное (у держателя пропадёт
    доступ) / удерживаемое чужое (нового не создать — только код)."""
    if dev.holder_client_id == client.id:
        await edit(cb, texts.device_delete_ask(dev, held=True), kb.confirm_delete_device(dev.id))
        return
    if dev.is_lent:
        await edit(cb, texts.device_delete_ask(dev, lent=True), kb.confirm_delete_device(dev.id))
        return
    only = await call(services.is_only_device, dev.id)
    await edit(cb, texts.device_delete_ask(dev, only=only), kb.confirm_delete_device(dev.id))


@router.callback_query(DelDeviceCB.filter(F.stage == "ask"))
async def device_delete_ask(cb: CallbackQuery, callback_data, client, services):
    dev = await call(mine_or_held, services, client, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await _show_delete_prompt(cb, services, client, dev)
    await cb.answer()


@router.callback_query(DelDeviceCB.filter(F.stage == "confirm"))
async def device_delete_confirm(cb: CallbackQuery, callback_data: DelDeviceCB, client, services):
    dev = await call(mine_or_held, services, client, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    if dev.holder_client_id == client.id:
        if not await devcore.delete_by_holder(cb, services, dev):
            return
        text, markup = await devices_payload(services, client)
        await edit(cb, screens.with_note(text, texts.device_removed(dev.name)), markup)
        return
    try:
        if dev.is_lent:
            await call(services.remove_device, dev.id)
            if dev.holder_tg_id:
                await notify_one(cb.bot, dev.holder_tg_id, texts.lent_device_deleted_by_owner_notice(dev))
        else:
            await remove_device_and_notify(cb.bot, services, dev.id)
    except ServiceError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await cb.answer()
    # итог — первой строкой экрана на месте вопроса, как итог создания:
    # «Устройства», а если удалили последнее — главная
    devices = await call(services.db.list_devices, client.id)
    used, limit = await call(services.device_quota, client.id)
    note = texts.device_deleted(dev.name, used, limit)
    if not devices and not await call(services.db.list_held_devices, client.id):
        text, markup = await main_payload(services, client)
    else:
        text, markup = await devices_payload(services, client)
    await edit(cb, screens.with_note(text, note), markup)
