"""
handlers/admin/devices.py — устройства глазами администратора, что ещё строит прежний слой:
старая «Выдать конфиг» (карточка профиля — прежним слоем), прежние сборки «📱 Мои устройства» и
карточки устройства (реестр экранов вне события, ручные блокировки) и приёмник ввода лимита
«✏️ Другое» прежнего слоя (его зовёт приёмник правки профиля).

Новое устройство профилю и место под него, перенос в другой профиль и удаление — над клиентом
агента в handlers/admin/devacts.py, экраны и прочие действия — в handlers/admin/devcards.py (их
роутеры — сразу за этим).
"""

from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.common import call, back_to_context, reask
from awgbot.bot.handlers.admin.panel import _bot
from awgbot.bot.handlers import devcore

router = Router(name="admin.devices")


# ─────────────────────────────────────────────────────────────────────────────
# Мои устройства (админ — такой же пользователь VPN): прежняя сборка
# ─────────────────────────────────────────────────────────────────────────────

async def my_devices_parts(services, chat_id: int = 0):
    ac = await call(services.admin_client)
    if ac is None:
        await call(services.ensure_admin_client)
        ac = await call(services.admin_client)
    devices = await call(services.db.list_devices, ac.id)
    used, limit = await call(services.device_quota, ac.id)
    from awgbot.bot import paging
    return (texts.my_devices_header(len(devices), limit),
            kb.admin_devices(devices, page=paging.page_of(chat_id, "devices"),
                             can_add=not limit or used < limit))


# ─────────────────────────────────────────────────────────────────────────────
# Карточка устройства: прежняя сборка; старая «Выдать конфиг»
# ─────────────────────────────────────────────────────────────────────────────

async def _back_target(services, dev) -> str:
    """«Назад» — из принадлежности устройства: без профиля, свои, профиль."""
    service_id = await call(services.db.get_service_client_id)
    if dev.client_id == service_id:
        return Menu(action="unassigned").pack()
    admin_own = await call(services.admin_client)
    if admin_own and dev.client_id == admin_own.id:
        return Menu(action="devices").pack()
    return ClientCB(action="open", client_id=dev.client_id).pack()


async def device_card_parts(services, dev, chat_id: int | None = None):
    """(текст, клавиатура) карточки устройства для админа; шлюз — карточка
    слота. `chat_id` — карточку открыли из «📱 Мои устройства»: «Назад» с
    карточки слота и её подэкранов ведёт туда же."""
    if dev.is_gateway:
        gw = await call(services.db.gateway_by_device, dev.id)
        slot = gw.id if gw is not None else 0
        if slot:
            from awgbot.bot.handlers.admin.panel import gateway_card_screen
            from awgbot.bot.handlers.common import card_from_devices
            if chat_id is not None:
                card_from_devices(chat_id)
            return await gateway_card_screen(services, slot, chat_id)
        return texts.gateway_device_card(dev, None), kb.gateway_card_button(0)   # без слота — только «Назад»
    client = await call(services.db.get_client, dev.client_id)
    plimit = int(client.traffic_limit) if client else 0
    service_id = await call(services.db.get_service_client_id)
    text = texts.admin_device_card(dev, client if dev.client_id != service_id else None,
                                   rf=await call(services.rf_device_card, dev),
                                   profile_limit_bytes=plimit, bot_username=_bot(services))
    return text, kb.device_actions(dev, is_admin=True, back_target=await _back_target(services, dev))


@router.callback_query(ClientCB.filter(F.action == "gen_for"))
async def admin_gen_for(cb: CallbackQuery, callback_data: ClientCB, services, state: FSMContext):
    """Кнопка старого образца «Выдать конфиг» — карточка профиля."""
    from awgbot.bot.handlers.admin.clients import client_open
    await client_open(cb, callback_data, services, state)


# ─────────────────────────────────────────────────────────────────────────────
# Лимит устройства: приёмник ввода прежнего слоя
# ─────────────────────────────────────────────────────────────────────────────

async def apply_device_limit_typed(message: Message, services, state: FSMContext, data: dict,
                                   gb_value: int) -> None:
    """Ввод «✏️ Другое» для лимита устройства (общий приёмник — в admin/clients/edit.py)."""
    dev = await call(services.db.get_device, data.get("dev_ref"))
    if dev is None:
        await state.clear()
        await back_to_context(message, services, {}, "admin")
        return
    note, ok = await devcore.apply_device_limit(services, dev, gb_value)
    if not ok:
        await reask(message, services, state, note)
        return
    await state.clear()
    await back_to_context(message, services, data, "admin", note=note)
