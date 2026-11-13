"""menu.py — часть пакета client (см. __init__), которую ещё строит прежний слой: переход в главную,
«💳 Подписка» и сборка «📱 Устройства» и карточки устройства для обработчиков, ещё не переведённых
на агента (добавление и удаление устройства, блокировка своей кнопкой, пауза).

Карточка и список здесь — те же экраны, что в devices.py над агентом, и печатают те же байты
(снимки экранов сверяют оба пути); уходят вместе с последним обработчиком, который их зовёт.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import store
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.common import call, content_finisher, edit
from awgbot.agent.enums import PauseMode, SubStatus
from .main import router, _bot_username, _show_main


# ── меню ─────────────────────────────────────────────────────────────────────

@router.callback_query(Menu.filter(F.action == "main"))
async def menu_main(cb: CallbackQuery, client, services, state: FSMContext):
    await state.clear()
    await cb.answer()
    await _show_main(None, services, client, via_edit=cb)


def _pause_flags(client) -> tuple[bool, bool]:
    """(paused_user, can_pause). «Снять» — только своя пауза (mode=user):
    административную снимает админ. «Пауза» — есть срок и дни на счету."""
    from awgbot.agent import blocks
    paused_any = (client.is_paused
                  or bool(int(client.block_reason) & int(blocks.ClientBlock.PAUSED)))
    paused_user = client.is_paused and client.pause_mode == PauseMode.USER
    can_pause = (not paused_any and bool(client.period_end)
                 and client.status == SubStatus.ACTIVE
                 and int(client.pause_balance_days) > 0)
    return paused_user, can_pause


async def sub_parts(services, client_id: int):
    """(текст, клавиатура) экрана «💳 Подписка» или None."""
    d = await call(services.client_info_data, client_id)
    if d is None:
        return None
    client = d["client"]
    paused_user, can_pause = _pause_flags(client)
    return (texts.subscription_text(client, routing_visible=d["routing"]),
            kb.subscription_kb(client.id, paused_user=paused_user, can_pause=can_pause))


@router.callback_query(Menu.filter(F.action == "info"))
async def menu_info(cb: CallbackQuery, client, services):
    parts = await sub_parts(services, client.id)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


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


async def _send_invite(message: Message, services, dev, code: str) -> None:
    """Приглашение другу: сообщение с кнопками «📤 Отправить» и «📋
    Скопировать», под ним — пояснение с «⬅️ В меню»."""
    bot = _bot_username(services) or (await message.bot.me()).username
    plain = texts.friend_invite_plain(dev.name, code, bot)
    link = f"https://t.me/{bot}?start={code}"
    sent = await message.answer(texts.friend_invite_message(dev.name, code, bot),
                                reply_markup=kb.invite_kb(plain, link))
    await call(store.of(services).add_content_msg_id, sent.chat.id, sent.message_id)
    await content_finisher(message, services, texts.finish_friend_invite(dev.name), "client")
