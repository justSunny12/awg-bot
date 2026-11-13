"""pause.py — часть пакета client (см. __init__): ручная блокировка своего устройства, постановка и
снятие паузы подписки — над клиентом агента.

Действия — операциями агента под ключом нажатия: держателям устройств владельца (о паузе) и второй
стороне устройства (о блокировке) агент говорит сам, событиями. Экраны до и после действия — над
агентом (bot/screens/home, bot/screens/devices); переход на экраны, которые ещё строит прежний слой,
— мостом реестра экранов (bot/screens/bridge).
"""
from __future__ import annotations

import datetime
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.agent.subscription.model import ADMIN_PAUSE
from awgbot.render import timeutil
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import BlockCB, PauseCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.inputs import parse_uint
from awgbot.bot.handlers.common import call, cleanup_content, edit, reask
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import home as hs
from awgbot.bot.states import PauseDays
from awgbot.bot.handlers import devsteps
from awgbot.proto.errors import ApiError
from .main import router
from .home import ADMIN_PAUSE_REFUSED, show_sub, user_pause_guard

ROLE = "client"


# ── ручная блокировка своего устройства ──────────────────────────────────────

async def _blockable(agent, who, callback_data: BlockCB) -> dv.Card | None:
    """Своё (не переданное — там управляет держатель) или удерживаемое чужое — карточкой: вопросу
    нужно имя владельца удерживаемого."""
    if callback_data.target != "dev":
        return None
    found = await dv.card(agent, callback_data.ref)
    if found is None:
        return None
    dev = found.device
    if dev.is_lent and dev.holder_client_id != dv.profile_of(who):
        return None
    return found


@router.callback_query(BlockCB.filter(F.action == "menu_block"))
async def client_block_ask(cb: CallbackQuery, callback_data: BlockCB, agent, who):
    """Блокировка — с подтверждением: может отрезать от бота."""
    found = await _blockable(agent, who, callback_data)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    dev = found.device
    held = dev.holder_client_id == dv.profile_of(who)          # чужое в держании: владелец узнает
    await edit(cb, texts.block_device_ask(dev.name, owner=texts.owner_link(dev) if held else ""),
               kb.block_device_confirm(dev.id))
    await cb.answer()


@router.callback_query(BlockCB.filter(F.action == "block"))
async def client_block_device(cb: CallbackQuery, callback_data: BlockCB, agent, who):
    found = await _blockable(agent, who, callback_data)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await devsteps.block_device(cb, agent, found.device.id, lambda d: dv.card_screen(agent, who, d))


@router.callback_query(BlockCB.filter(F.action == "menu_unblock"))
async def client_unblock_device(cb: CallbackQuery, callback_data: BlockCB, agent, who):
    """Снимает ТОЛЬКО свою причину; причины администратора остаются."""
    found = await _blockable(agent, who, callback_data)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await devsteps.unblock_device(cb, agent, found.device, lambda d: dv.card_screen(agent, who, d))


# ── пауза подписки: постановка и снятие ──────────────────────────────────────

async def _enter_pause(cb_or_msg, agent, who, store, days: int, *, via_cb: CallbackQuery | None) -> None:
    """Поставить паузу и показать итог первой строкой экрана «💳 Подписка»
    (там же «▶️ Снять паузу»); аварийный код (если почтовый выход включён) —
    отдельным сообщением: его надо сохранить."""
    pid = dv.profile_of(who)
    try:
        got = await agent.subscription.pause(pid, days or None)
    except ApiError as e:
        if e.name != "failed":
            raise
        if via_cb is not None:
            await via_cb.answer(texts.pause_unavailable(), show_alert=True)
            await show_sub(via_cb, agent, who)
        else:
            await bridge.back_to_context(cb_or_msg, store, {"ctx_kind": "sub"}, ROLE,
                                         note="⚠️ " + texts.pause_unavailable())
        return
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
        await via_cb.answer(f"Пауза: {got.reserved_days} дн.")
        await cleanup_content(message.bot, store, message.chat.id, keep=message.message_id)
        await edit(via_cb, with_note(parts[0], summary), parts[1])
    else:
        await bridge.back_to_context(message, store, {"ctx_kind": "sub"}, ROLE, note=summary)
    if got.code:
        where = await agent.mail.resume_where()
        if where.enabled:
            await message.answer(texts.pause_emergency_code(got.code, where.address))


@router.callback_query(PauseCB.filter(F.action == "pick"))
async def pause_pick(cb: CallbackQuery, callback_data: PauseCB, agent, who, store, state: FSMContext):
    """Выбор дней = подтверждение: пауза ставится сразу."""
    await state.clear()
    avail = await agent.subscription.pause_available(dv.profile_of(who))
    days = max(1, min(int(callback_data.days), avail))
    await _enter_pause(cb, agent, who, store, days, via_cb=cb)


@router.message(PauseDays.value, RoleFilter("client"))
async def pause_other_apply(message: Message, agent, who, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    avail = await agent.subscription.pause_available(dv.profile_of(who))
    days = parse_uint(raw, 1, avail)
    if days is None:
        await reask(message, store, state, texts.pause_days_bad(avail))
        return
    await state.clear()
    await _enter_pause(message, agent, who, store, days, via_cb=None)


@router.callback_query(PauseCB.filter(F.action == "resume"))
async def pause_resume(cb: CallbackQuery, callback_data: PauseCB, agent, who):
    """Снять паузу — сразу: сколько спишется, видно на экране подписки."""
    if not await user_pause_guard(cb, agent, who):
        return
    # держателям — событием «снял владелец»; ему самому — итог на экране, а не сообщение
    try:
        got = await agent.subscription.resume(dv.profile_of(who), by="owner")
    except ApiError as e:
        if e.name == "denied" and e.data.get("why") == ADMIN_PAUSE:
            # паузу администратора поставили, пока экран показывал свою: снимает её только он
            await cb.answer(ADMIN_PAUSE_REFUSED, show_alert=True)
        elif e.name == "failed":
            await cb.answer(ui.Toast.not_paused, show_alert=True)
        else:
            raise
        await show_sub(cb, agent, who)
        return
    await cb.answer(ui.Toast.pause_lifted)
    parts = await hs.sub_parts(agent, who)   # итог — первой строкой того же экрана
    if parts is not None:
        new_end = timeutil.parse_iso(got.end) if got.end else None
        await edit(cb, with_note(parts[0], texts.pause_resumed_self(got.days, new_end)), parts[1])


__all__ = ["_blockable", "client_block_ask", "client_block_device", "client_unblock_device", "_enter_pause",
           "pause_pick", "pause_other_apply", "pause_resume"]
