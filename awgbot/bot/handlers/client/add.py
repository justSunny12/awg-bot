"""add.py — часть пакета client (см. __init__): удаление устройства — над клиентом агента.

Вопрос читает карточку устройства (bot/screens/devices), удаление — операция агента под ключом
нажатия (handlers/devsteps): держателю переданного (своё удалил владелец) и владельцу удерживаемого
(чужое удалил держатель) агент говорит сам, событием. Итог — первой строкой «📱 Устройства», а если
удалили последнее — главной (bot/screens/home). Добавление устройства — adding.py.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot import screens
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import home as hs
from awgbot.bot.handlers import devsteps
from .main import router


# ── удаление ─────────────────────────────────────────────────────────────────

async def _show_delete_prompt(cb, agent, who, dev: dv.DeviceView):
    """Четыре вопроса: своё / единственное / переданное (у держателя пропадёт
    доступ) / удерживаемое чужое (нового не создать — только код)."""
    if dev.holder_client_id == dv.profile_of(who):
        await edit(cb, texts.device_delete_ask(dev, held=True), kb.confirm_delete_device(dev.id))
        return
    if dev.is_lent:
        await edit(cb, texts.device_delete_ask(dev, lent=True), kb.confirm_delete_device(dev.id))
        return
    # единственное — по местам своего профиля (устройство своё: держателем этот профиль не бывает)
    only = int(await agent.devices.count(dev.client_id)) <= 1
    await edit(cb, texts.device_delete_ask(dev, only=only), kb.confirm_delete_device(dev.id))


@router.callback_query(DelDeviceCB.filter(F.stage == "ask"))
async def device_delete_ask(cb: CallbackQuery, callback_data, agent, who):
    found = await dv.card(agent, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await _show_delete_prompt(cb, agent, who, found.device)
    await cb.answer()


@router.callback_query(DelDeviceCB.filter(F.stage == "confirm"))
async def device_delete_confirm(cb: CallbackQuery, callback_data: DelDeviceCB, agent, who):
    found = await dv.card(agent, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    dev = found.device
    if dev.holder_client_id == dv.profile_of(who):
        if not await devsteps.delete_by_holder(cb, agent, dev.id):
            return
        listed = await dv.listing(agent, dv.profile_of(who))
        text, markup = dv.list_parts(listed, who)
        await edit(cb, screens.with_note(text, texts.device_removed(dev.name)), markup)
        return
    if not await devsteps.remove(cb, agent, dev.id):
        return
    await cb.answer()
    # итог — первой строкой экрана на месте вопроса, как итог создания:
    # «Устройства», а если удалили последнее — главная
    listed = await dv.listing(agent, dv.profile_of(who))
    note = texts.device_deleted(dev.name, listed.used, listed.limit)
    parts = None
    if not listed.own and not listed.held:
        parts = await hs.main_parts(agent, who)
    if parts is None:
        parts = dv.list_parts(listed, who)
    text, markup = parts
    await edit(cb, screens.with_note(text, note), markup)
