"""pause.py — часть пакета client (см. __init__), которую ещё ведёт прежний слой: ручная блокировка
своего устройства, постановка и снятие паузы подписки.

Постановка и снятие паузы — действия прежнего слоя: вокруг них он говорит держателям устройств
владельца (событиями), а модуль подписок агента сам этого не делает. Экраны до и после действия —
над агентом (bot/screens/home). Блокировка своего устройства — через общий модуль устройств
(handlers/devcore), который ещё на прежнем слое.
"""
from __future__ import annotations

import datetime
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.render import timeutil
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import BlockCB, PauseCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.inputs import parse_uint
from awgbot.bot.notifier import send_notifications
from awgbot.bot.handlers.common import call, cleanup_content, edit, mine_or_held, reask
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import home as hs
from awgbot.bot.states import PauseDays
from awgbot.bot.handlers import devcore
from .main import router
from .menu import device_card_parts
from .home import show_sub, user_pause_guard

ROLE = "client"


# ── ручная блокировка своего устройства ──────────────────────────────────────

async def _blockable(services, client, callback_data: BlockCB):
    """Своё (не переданное — там управляет держатель) или удерживаемое чужое."""
    if callback_data.target != "dev":
        return None
    dev = await call(mine_or_held, services, client, callback_data.ref)
    if dev is None or (dev.is_lent and dev.holder_client_id != client.id):
        return None
    return dev


@router.callback_query(BlockCB.filter(F.action == "menu_block"))
async def client_block_ask(cb: CallbackQuery, callback_data: BlockCB, client, services):
    """Блокировка — с подтверждением: может отрезать от бота."""
    dev = await _blockable(services, client, callback_data)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    held = dev.holder_client_id == client.id          # чужое в держании: владелец узнает
    await edit(cb, texts.block_device_ask(dev.name, owner=texts.owner_link(dev) if held else ""),
               kb.block_device_confirm(dev.id))
    await cb.answer()


@router.callback_query(BlockCB.filter(F.action == "block"))
async def client_block_device(cb: CallbackQuery, callback_data: BlockCB, client, services):
    dev = await _blockable(services, client, callback_data)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await devcore.block_device(cb, services, dev, lambda d: device_card_parts(services, client, d))


@router.callback_query(BlockCB.filter(F.action == "menu_unblock"))
async def client_unblock_device(cb: CallbackQuery, callback_data: BlockCB, client, services):
    """Снимает ТОЛЬКО свой USER-бит; админские биты остаются."""
    dev = await _blockable(services, client, callback_data)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await devcore.unblock_device(cb, services, dev, lambda d: device_card_parts(services, client, d))


# ── пауза подписки: постановка и снятие ──────────────────────────────────────

async def _enter_pause(cb_or_msg, services, agent, who, store, days: int, *,
                       via_cb: CallbackQuery | None) -> None:
    """Поставить паузу и показать итог первой строкой экрана «💳 Подписка»
    (там же «▶️ Снять паузу»); аварийный код (если почтовый выход включён) —
    отдельным сообщением: его надо сохранить."""
    pid = dv.profile_of(who)
    ok, reserved, notes, code = await call(services.enter_pause, pid, days or None)
    if not ok:
        if via_cb is not None:
            await via_cb.answer(texts.pause_unavailable(), show_alert=True)
            await show_sub(via_cb, agent, who)
        else:
            await bridge.back_to_context(cb_or_msg, store, {"ctx_kind": "sub"}, ROLE,
                                         note="⚠️ " + texts.pause_unavailable())
        return
    await send_notifications(cb_or_msg.bot, notes)     # друзьям — о постановке
    found = await hs.sub_screen(agent, who)
    if found is None:
        return
    fresh, parts = found
    until = timeutil.fmt_end_ui(
        timeutil.parse_iso(fresh.pause_active_since)
        + datetime.timedelta(days=int(fresh.pause_reserved_days)))
    summary = texts.pause_entered_summary(until)
    message = via_cb.message if via_cb is not None else cb_or_msg
    if via_cb is not None:
        await via_cb.answer(f"Пауза: {reserved} дн.")
        await cleanup_content(message.bot, store, message.chat.id, keep=message.message_id)
        await edit(via_cb, with_note(parts[0], summary), parts[1])
    else:
        await bridge.back_to_context(message, store, {"ctx_kind": "sub"}, ROLE, note=summary)
    if code:
        where = await agent.mail.resume_where()
        if where.enabled:
            await message.answer(texts.pause_emergency_code(code, where.address))


@router.callback_query(PauseCB.filter(F.action == "pick"))
async def pause_pick(cb: CallbackQuery, callback_data: PauseCB, services, agent, who, store, state: FSMContext):
    """Выбор дней = подтверждение: пауза ставится сразу."""
    await state.clear()
    avail = await agent.subscription.pause_available(dv.profile_of(who))
    days = max(1, min(int(callback_data.days), avail))
    await _enter_pause(cb, services, agent, who, store, days, via_cb=cb)


@router.message(PauseDays.value, RoleFilter("client"))
async def pause_other_apply(message: Message, services, agent, who, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    avail = await agent.subscription.pause_available(dv.profile_of(who))
    days = parse_uint(raw, 1, avail)
    if days is None:
        await reask(message, store, state, texts.pause_days_bad(avail))
        return
    await state.clear()
    await _enter_pause(message, services, agent, who, store, days, via_cb=None)


@router.callback_query(PauseCB.filter(F.action == "resume"))
async def pause_resume(cb: CallbackQuery, callback_data: PauseCB, services, agent, who):
    """Снять паузу — сразу: сколько спишется, видно на экране подписки."""
    if not await user_pause_guard(cb, agent, who):
        return
    # держателям — событием «снял владелец»; ему самому — итог на экране, а не сообщение
    ok, actual, new_end, _ = await call(services.exit_pause, dv.profile_of(who), auto=False, by="owner")
    if not ok:
        await cb.answer(ui.Toast.not_paused, show_alert=True)
        await show_sub(cb, agent, who)
        return
    await cb.answer(ui.Toast.pause_lifted)
    parts = await hs.sub_parts(agent, who)   # итог — первой строкой того же экрана
    if parts is not None:
        await edit(cb, with_note(parts[0], texts.pause_resumed_self(actual, new_end)), parts[1])


__all__ = ["_blockable", "client_block_ask", "client_block_device", "client_unblock_device", "_enter_pause",
           "pause_pick", "pause_other_apply", "pause_resume"]
