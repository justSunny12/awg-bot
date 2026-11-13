"""move.py — переезд кнопкой и возврат в карточке резерва над клиентом агента: «🔀 Переезд на
«Beta»» → диалог (Т-Р10) → живое сообщение хода (Т-Р10б; его правят такты автомата —
movebridge.refresh_live); «↩️ Вернуть пользователей» (основа, рычаг «по кнопке»); «⚠️ Вернуть без
«Beta»» (С9); «↩️ Вернуть всё на «Alpha»» (резерв, Т-Р12 → `evict`); «📤 Вернуть бота на «Beta»»
(пульт у основы).

Диалоги читают модуль резерва агента, кнопки «да» — его действия от нажавшего под ключом события:
тело резерва как есть, его кортежи действий исполняет прежний исполнитель, и операция отвечает,
когда они исполнены, — карточка после ответа видит их итог. Свой адрес сервера в диалогах возврата —
чтением «🌐 DNS-записи» (`reserve.dns`): оно берёт адрес без записи.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.agent.reserve.move.model import Delivery
from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs, rsvmove as rm
from awgbot.bot.texts.reserve import pult as pult_t, section as st_t
from awgbot.bot.tg import poll
from awgbot.proto.errors import ApiError

from .._router import router

# чей вопрос getWebhookInfo — строкой журнала, если Telegram не ответил
FORCE_ASKS = "рычаг «вернуть без резерва»"


async def _card(cb: CallbackQuery, agent) -> None:
    """Карточка резерва на месте сообщения — после действия кнопки."""
    await edit(cb, *await rs.screen(agent, cb.bot))


# ── переезд кнопкой ──────────────────────────────────────────────────────────

@router.callback_query(RsvCB.filter(F.action == "move"))
async def move_ask(cb: CallbackQuery, agent, **_):
    ask = await agent.reserve.move_ask()
    if ask.why:
        await cb.answer(ui.toast_cap(ask.why), show_alert=True)
        return
    await edit(cb, st_t.move_dialog(rm.move_dict(ask)), rkb.confirm_move())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "move_yes"))
async def move_go(cb: CallbackQuery, agent, **_):
    try:
        live = await agent.reserve.move(cb.message.chat.id, cb.message.message_id)
    except ApiError as e:
        await cb.answer(rm.refused(e), show_alert=True)
        return
    await edit(cb, st_t.move_live(rm.live_dict(live)), None)
    await cb.answer("Перевод начат")


# ── возврат (основа, рычаг «по кнопке») ──────────────────────────────────────

async def _own_ip(agent) -> str:
    """Свой адрес сервера для диалогов возврата («запись вернётся на …») — тем же резолвом тела, что
    у прежнего диалога, но без записи: новый адрес запомнит ближайший резолв с записью."""
    return (await agent.reserve.dns()).own_ip


async def back_ask(cb: CallbackQuery, agent, **_):
    """«↩️ Вернуть пользователей» у основы (рычаг «по кнопке»): диалог Т-Р11б. Зовётся
    из reserve/guest.py — там единственный хендлер этого действия."""
    ask = await agent.reserve.return_ask()
    if ask.why:
        await cb.answer(ui.toast_cap(ask.why), show_alert=True)
        return
    await edit(cb, st_t.return_dialog(rm.return_dict(ask, await _own_ip(agent))), rkb.confirm_return())
    await cb.answer()


async def back_go(cb: CallbackQuery, agent, **_):
    try:
        await agent.reserve.return_start()
    except ApiError as e:
        await cb.answer(rm.refused(e), show_alert=True)
        return
    await _card(cb, agent)
    await cb.answer("Возврат начат")


# ── вернуть пользователей к основе (резерв) ──────────────────────────────────

@router.callback_query(RsvCB.filter(F.action == "force"))
async def force_ask(cb: CallbackQuery, agent, **_):
    """С9: резерв не на связи — вернуть пользователей без него (диалог)."""
    ask = await agent.reserve.force_ask()
    if ask.why:
        await cb.answer(ui.toast_cap(ask.why), show_alert=True)
        return
    await edit(cb, st_t.force_dialog(rm.force_dict(ask, await _own_ip(agent))), rkb.confirm_force())
    await cb.answer()


async def _delivery(bot) -> Delivery | None:
    """Что Telegram говорит о получателе сообщений бота (getWebhookInfo ботом обработчика, вебхук не
    снимается); не ответил — None. Адрес приёма агенту не нужен — только стоит ли он."""
    raw = await poll.webhook_info(bot, FORCE_ASKS) if bot is not None else None
    if raw is None:
        return None
    return Delivery(addressed=bool(str(raw.get("url") or "")), pending=max(0, int(raw.get("pending_update_count") or 0)),
                    error_at=max(0, int(raw.get("last_error_date") or 0)))


@router.callback_query(RsvCB.filter(F.action == "force_yes"))
async def force_go(cb: CallbackQuery, agent, **_):
    ask = await agent.reserve.force_ask()                   # рычаг вообще возможен — до запроса Telegram
    if ask.why:
        await cb.answer(ui.toast_cap(ask.why), show_alert=True)
        return
    try:
        await agent.reserve.force(await _delivery(cb.bot))
    except ApiError as e:
        await cb.answer(rm.refused(e), show_alert=True)
        return
    await _card(cb, agent)
    await cb.answer("Запись возвращается, Telegram забираю")


@router.callback_query(RsvCB.filter(F.action == "pult_give"))
async def pult_give(cb: CallbackQuery, agent, **_):
    """«📤 Вернуть бота на «Beta»» (пульт у основы): слово паре, вебхук поставит гость."""
    try:
        await agent.reserve.pult_give()
    except ApiError as e:
        await cb.answer(rm.refused(e), show_alert=True)
        return
    await _card(cb, agent)
    await cb.answer(pult_t.GIVE_TOAST)


@router.callback_query(RsvCB.filter(F.action == "evict"))
async def evict_ask(cb: CallbackQuery, agent, **_):
    ask = await agent.reserve.evict_ask()
    if ask.why:
        await cb.answer(ui.toast_cap(ask.why), show_alert=True)
        return
    await edit(cb, st_t.evict_dialog(ask.name), rkb.confirm_evict())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "evict_yes"))
async def evict_go(cb: CallbackQuery, agent, **_):
    try:
        await agent.reserve.evict()
    except ApiError as e:
        await cb.answer(rm.refused(e), show_alert=True)
        return
    await _card(cb, agent)
    await cb.answer("Просьба о возврате отправлена")
