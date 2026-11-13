"""
handlers/friend.py — роутер роли invited: ГОСТЬ.

Гость — профиль без своей подписки, держит устройства, переданные ему одним
владельцем. Экраны — по образу экранов пользователя: главный (VPN и РФ-доступ, подписка
владельца, трафик), «📱 Устройства», карточка устройства (выдача, блокировка,
удаление), помощь с теми же гайдами, что у пользователя. Ничего структурного
(добавить, передать, переименовать) гость не может: имя и слот — у владельца.

Экраны и действия — над клиентом агента (handlers/holder.py, bot/screens/held.py); здесь —
роутер с обработчиками в прежнем порядке, ссылки и коды в /start (ссылки на экраны и списки идут
общими входами прежнего слоя) и прежние сборки главной, списка и карточки — реестру экранов вне
события (обработчик позван напрямую, клиента агента в данных нет).
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, FriendCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.common import call, edit, show_screen
from awgbot.bot.handlers.holder import (friend_block_ask, friend_block_do, friend_connect_menu, friend_delete_ask,
                                        friend_delete_confirm, friend_gen, friend_list, friend_open, friend_refresh,
                                        friend_start, friend_unblock, show_main)

router = Router(name="friend")
router.message.filter(RoleFilter("invited"))
router.callback_query.filter(RoleFilter("invited"))


# ── экраны ───────────────────────────────────────────────────────────────────

async def _held(services, client, device_id: int = 0):
    """Устройства, которые держит гость; с device_id — одно из них или None."""
    devs = await call(services.db.list_held_devices, client.id)
    if not device_id:
        return devs
    return next((d for d in devs if d.id == device_id), None)


async def held_one(services, client, device_id: int):
    return await _held(services, client, device_id)


async def guest_main_payload(services, client):
    """(text, markup) главного экрана гостя."""
    devs = await _held(services, client)
    donor = await call(services.db.get_client, devs[0].client_id) if devs else None
    server_ok = await call(services.server_ok_cached)
    routing_ok = await call(services.routing_health_for_client, client)   # None — фичи нет
    routing_on = await call(services.routing_profile_on, client.id) if routing_ok is not None else False
    text = texts.greeting_guest(client.tg_name or client.name, server_ok, donor, devs, routing_ok,
                                routing_on=routing_on,
                                bot_username=getattr(services, "bot_username", "") or "")
    return (text, kb.guest_main(routing_visible=routing_ok is not None, client_id=client.id,
                                has_devices=bool(devs)))


async def devices_payload(services, client, chat_id: int = 0):
    devs = await _held(services, client)
    from awgbot.bot import paging
    return (texts.devices_header(len(devs), 0, devs, guest=True),
            kb.guest_devices(devs, page=paging.page_of(chat_id or client.tg_id, "gdevices")))


async def card_payload(services, dev):
    owner = await call(services.db.get_client, dev.client_id)
    return (texts.device_card_held(dev, int(owner.traffic_limit) if owner else 0),
            kb.held_device_actions(dev, FriendCB(action="list").pack(), cb_cls=FriendCB))


@router.message(CommandStart(deep_link=True))
async def friend_start_with_code(message: Message, command: CommandObject, client, services, agent, who, store,
                                 state: FSMContext):
    """/start {payload} у гостя: ссылка на экран (РФ-доступ, устройство), ещё
    одно устройство от того же владельца или переход во владельцы."""
    from awgbot.bot import links
    from awgbot.bot.handlers.client import open_list_link, take_code_as_member
    await state.clear()                       # иначе текст после «➕ Сайт» ушёл бы в routing_add_apply
    payload = (command.args or "").strip()
    if await open_list_link(message, services, "invited", client, payload):
        return
    bare, new = links.strip_new(payload)
    link = links.parse_client(bare)
    if link is not None:
        if not await show_screen(message, services, "invited", client, *link, new=new):
            await show_main(message, agent, who, store)
        return
    await take_code_as_member(message, agent, store, payload)     # код — по исходному параметру


@router.message(Command("code"))
async def friend_code(message: Message, command: CommandObject, agent, store, state: FSMContext):
    from awgbot.bot.handlers.client import take_code_as_member
    await state.clear()
    code = (command.args or "").strip()
    if not code:
        await message.answer(texts.CODE_NO_ARG)
        return
    await take_code_as_member(message, agent, store, code)


# экраны и действия над агентом — в прежнем порядке регистрации (handlers/holder.py)
router.message.register(friend_start, CommandStart())
router.callback_query.register(friend_refresh, FriendCB.filter(F.action == "refresh"))
router.callback_query.register(friend_list, FriendCB.filter(F.action == "list"))
router.callback_query.register(friend_open, FriendCB.filter(F.action == "open"))
router.callback_query.register(friend_connect_menu, FriendCB.filter(F.action == "connect_menu"))
router.callback_query.register(friend_gen, FriendCB.filter(F.action.in_(kb.GEN_ACTIONS)))
router.callback_query.register(friend_block_ask, BlockCB.filter(F.action == "menu_block"))
router.callback_query.register(friend_block_do, BlockCB.filter(F.action == "block"))
router.callback_query.register(friend_unblock, BlockCB.filter(F.action == "menu_unblock"))
router.callback_query.register(friend_delete_ask, DelDeviceCB.filter(F.stage == "ask"))
router.callback_query.register(friend_delete_confirm, DelDeviceCB.filter(F.stage == "confirm"))


# ── помощь: те же гайды, что у пользователя (handlers/guide.py) ──────────────

@router.callback_query(FriendCB.filter(F.action == "help"))
async def friend_help(cb: CallbackQuery):
    """С главной — выход «⬅️ В меню»; «✅ Настрою сам» — только сразу после активации."""
    await edit(cb, texts.HELP_INTRO, kb.help_menu(guest=True))
    await cb.answer()


__all__ = ["router", "guest_main_payload", "devices_payload", "card_payload", "held_one", "friend_start_with_code",
           "friend_code", "friend_help", "friend_start", "friend_refresh", "friend_list", "friend_open",
           "friend_connect_menu", "friend_gen", "friend_block_ask", "friend_block_do", "friend_unblock",
           "friend_delete_ask", "friend_delete_confirm"]
