"""
handlers/admin/devices.py — устройства глазами администратора, что ещё строит прежний слой:
прежние сборки «📱 Мои устройства» и карточки устройства (реестр экранов вне события, ручные
блокировки). Старая «Выдать конфиг» — здесь же, на прежнем месте регистрации, но ведёт на карточку
профиля над клиентом агента.

Новое устройство профилю и место под него, перенос в другой профиль и удаление — над клиентом
агента в handlers/admin/devacts.py, экраны и прочие действия — в handlers/admin/devcards.py (их
роутеры — сразу за этим).
"""

from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.common import call
from awgbot.bot.handlers.admin.panel import _bot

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
# Карточка устройства: прежняя сборка; старая «Выдать конфиг» — карточка профиля над агентом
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
async def admin_gen_for(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    """Кнопка старого образца «Выдать конфиг» — карточка профиля (над клиентом агента)."""
    from awgbot.bot.handlers.admin.clients import profile_open
    await profile_open(cb, callback_data, agent, state)
