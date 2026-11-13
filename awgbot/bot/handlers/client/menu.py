"""menu.py — часть пакета client (см. __init__), которую ещё строит прежний слой: «💳 Подписка», «📱
Устройства» и карточка устройства для реестра экранов вне события (обработчик позван напрямую).
Удаление устройства и блокировка своей кнопкой перешли на агента — эти сборки зовёт только реестр.

Эти экраны — те же, что над агентом (bot/screens/home.py, bot/screens/devices.py), и печатают те же
байты (снимки экранов сверяют оба пути); уходят вместе с последним, кто их зовёт.
"""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.common import call
from awgbot.bot.screens.home import pause_flags


async def sub_parts(services, client_id: int):
    """(текст, клавиатура) экрана «💳 Подписка» или None."""
    d = await call(services.client_info_data, client_id)
    if d is None:
        return None
    client = d["client"]
    paused_user, can_pause = pause_flags(client)
    return (texts.subscription_text(client, routing_visible=d["routing"]),
            kb.subscription_kb(client.id, paused_user=paused_user, can_pause=can_pause))


# ── устройства: сборка для обработчиков прежнего слоя ────────────────────────

async def devices_payload(services, client, chat_id: int = 0):
    devices = await call(services.db.list_devices, client.id)
    held = await call(services.db.list_held_devices, client.id)
    used, limit = await call(services.device_quota, client.id)
    from awgbot.bot import paging
    return (texts.devices_header(used, limit, held),
            kb.client_devices(devices, held, page=paging.page_of(chat_id or client.tg_id, "devices"),
                              add=not limit or used < limit))


async def device_card_parts(services, client, dev):
    """Карточка с точки зрения пользователя: своё — полная; своё переданное — имя,
    лимит, удаление; чужое, которое он держит — карточка держателя."""
    back = Menu(action="devices").pack()
    if dev.holder_client_id == client.id:
        owner = await call(services.db.get_client, dev.client_id)
        return (texts.device_card_held(dev, int(owner.traffic_limit) if owner else 0),
                kb.held_device_actions(dev, back))
    if dev.is_lent:
        return texts.device_card_lent(dev, int(client.traffic_limit)), kb.lent_out_device_actions(dev, back)
    return (texts.device_card_own(dev, int(client.traffic_limit)),
            kb.device_actions(dev, is_admin=False, back_target=back))
