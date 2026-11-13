"""holder.py — экраны и действия гостя-держателя над клиентом агента: главная, «📱 Устройства»,
карточка устройства, выдача ссылки, QR и файла, блокировка своей кнопкой, удаление переданного.

Гость — профиль без своей подписки, держит устройства, переданные ему одним владельцем; ничего
структурного (добавить, передать, переименовать) он не может: имя и место — у владельца. Чтения —
пачками экранов (bot/screens/held), действия — операциями агента под ключом нажатия (шаги — общие с
пользователем, handlers/devsteps). Права на устройство решает агент: чужое и несуществующее для
экрана одно — «устройства нет»; что сказать владельцу (удалил, заблокировал), агент решает по
актору и говорит событием.

Обработчики регистрирует роутер гостя (handlers/friend.py) в прежнем порядке: там же — ссылки и
коды в /start, которые ещё идут через прежние экраны.
"""
from __future__ import annotations

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, screens, texts, ui
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, FriendCB
from awgbot.bot.handlers import devsteps
from awgbot.bot.handlers.common import (cleanup_content, drop_message, edit, edit_nav, purge_menus, send_device_config,
                                        send_menu)
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import held as hs
from awgbot.proto.errors import ApiError


async def show_main(target: Message, agent, who, store) -> None:
    """Главная гостя новым сообщением: служебные сообщения убираются, прежнее меню гаснет."""
    parts = await hs.main_parts(agent, who, target.from_user)
    if parts is None:
        return
    await cleanup_content(target.bot, store, target.chat.id)
    await send_menu(target, store, *parts)


async def friend_start(message: Message, agent, who, store, state: FSMContext):
    await state.clear()
    await purge_menus(message.bot, store, message.chat.id)   # /start = заново
    await show_main(message, agent, who, store)


async def friend_refresh(cb: CallbackQuery, agent, who, store, state: FSMContext):
    """Главная на месте: «В меню» из завершителя и из списка."""
    await state.clear()
    parts = await hs.main_parts(agent, who, cb.from_user)
    if parts is None:
        await cb.answer()
        return
    await cleanup_content(cb.bot, store, cb.message.chat.id, keep=cb.message.message_id)
    await edit_nav(cb, store, *parts)
    await cb.answer()


async def friend_list(cb: CallbackQuery, agent, who):
    await edit(cb, *await hs.list_screen(agent, who, cb.message.chat.id))
    await cb.answer()


async def friend_open(cb: CallbackQuery, callback_data: FriendCB, agent, who):
    parts = await hs.card_screen(agent, who, callback_data.device_id)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


async def friend_connect_menu(cb: CallbackQuery, callback_data: FriendCB, agent, who):
    """Кнопка старого образца — карточка с рядом выдачи."""
    await friend_open(cb, callback_data, agent, who)


async def friend_gen(cb: CallbackQuery, callback_data: FriendCB, agent, who, store):
    """Ссылка/QR/файл. device_id=0 — с главного экрана: одно устройство —
    сразу выдача, несколько — выбор."""
    devs = await hs.listing(agent)
    if not callback_data.device_id:
        if not devs:
            await cb.answer(texts.GUEST_NO_DEVICES_TOAST, show_alert=True)
            return
        if len(devs) > 1:
            await edit(cb, kb.PICK_DEVICE_PROMPT[callback_data.action],
                       kb.guest_pick_device(devs, callback_data.action,
                                            page=paging.page_of(cb.message.chat.id, "gpick")))
            await cb.answer()
            return
        dev = devs[0]
    else:
        found = next((d for d in devs if d.id == callback_data.device_id), None)
        if found is None:
            await cb.answer(ui.Toast.no_device, show_alert=True)
            return
        dev = found
    kind = kb.gen_kind(callback_data.action)
    await drop_message(cb, store)
    try:
        cfg = await agent.configs.of_device(dev.id)
        await send_device_config(cb.message, store, dev, kind, finisher=kb.friend_finisher(),
                                 config={"vpn": cfg.vpn, "conf": cfg.conf})
    except ApiError as e:
        if not dv.issue_refused(e):
            raise
        await cb.message.answer(texts.issue_failed(e))
        await show_main(cb.message, agent, who, store)
    await cb.answer()


# ── блокировка своей кнопкой (с подтверждением) ──────────────────────────────

async def _card(agent, who, device: int):
    return await hs.card_screen(agent, who, device)


async def friend_block_ask(cb: CallbackQuery, callback_data: BlockCB, agent, who):
    found = await hs.card(agent, who, callback_data.ref) if callback_data.target == "dev" else None
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    dev = found.device
    await edit(cb, texts.block_device_ask(dev.name, owner=texts.owner_link(dev)),
               kb.block_device_confirm(dev.id, guest=True))
    await cb.answer()


async def friend_block_do(cb: CallbackQuery, callback_data: BlockCB, agent, who):
    found = await hs.card(agent, who, callback_data.ref) if callback_data.target == "dev" else None
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await devsteps.block_device(cb, agent, found.device.id, lambda d: _card(agent, who, d))


async def friend_unblock(cb: CallbackQuery, callback_data: BlockCB, agent, who):
    found = await hs.card(agent, who, callback_data.ref) if callback_data.target == "dev" else None
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await devsteps.unblock_device(cb, agent, found.device, lambda d: _card(agent, who, d))


# ── удаление переданного устройства держателем ──────────────────────────────

async def friend_delete_ask(cb: CallbackQuery, callback_data: DelDeviceCB, agent):
    devs = await hs.listing(agent)
    dev = next((d for d in devs if d.id == callback_data.device_id), None)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    # единственное — предупреждение: новое гостю только по новому приглашению
    await edit(cb, texts.device_delete_ask(dev, held=True, only=len(devs) == 1),
               kb.confirm_delete_device(dev.id, guest=True))
    await cb.answer()


async def friend_delete_confirm(cb: CallbackQuery, callback_data: DelDeviceCB, agent, who):
    found = await hs.card(agent, who, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    dev = found.device
    if not await devsteps.delete_by_holder(cb, agent, dev.id):
        return
    # итог первой строкой: «📱 Устройства», как у пользователя; удалили последнее — главная
    devs = await hs.listing(agent)
    if devs:
        text, markup = hs.list_parts(devs, who, cb.message.chat.id)
    else:
        parts = await hs.main_parts(agent, who, cb.from_user)
        if parts is None:
            return
        text, markup = parts
    await edit(cb, screens.with_note(text, texts.device_removed(dev.name)), markup)


__all__ = ["friend_block_ask", "friend_block_do", "friend_connect_menu", "friend_delete_ask", "friend_delete_confirm",
           "friend_gen", "friend_list", "friend_open", "friend_refresh", "friend_start", "friend_unblock", "show_main"]
