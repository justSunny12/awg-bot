"""invite.py — приглашение в пару (пригласивший) над клиентом агента: «📤 Пригласить» — строка в
живом сообщении (Т-Р2); приём кода (Т-Р7) и попытки; «⬅️ Отменить». Кнопка «✏️ Ввести код» — views.
Сообщение приглашения — обычное сообщение, не живое меню: его правит ход сопряжения.

Выпуск, запоминание сообщения с подъёмом канала пары, сверка кода с шагом канала по итогу и отмена —
действия модуля резерва от нажавшего; строка приглашения несёт закрытый ключ линка — ответ действия
показывается один раз.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.reserve.acts.model import FOREIGN
from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.asking import ask_next
from awgbot.bot.handlers.common import cleanup_content, edit, edit_nav
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.states import ReserveInviteCode
from awgbot.bot.texts.reserve import pairing as pt
from awgbot.proto.errors import ApiError

from .._router import router
from .livemsg import edit_live


@router.callback_query(RsvCB.filter(F.action == "invite"))
async def invite(cb: CallbackQuery, agent, state: FSMContext):
    await state.clear()
    try:
        got = await agent.reserve.invite()
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    st = rs.invite_dict(got.invite)
    if got.stale:
        await edit_live(cb.bot, {"msg": list(got.stale)}, pt.INVITE_STALE, rkb.final())
    sent = await cb.message.answer(pt.invite_message(st, got.token), reply_markup=rkb.invite_message(got.invite.id))
    await agent.reserve.invite_message_put(sent.chat.id, sent.message_id)
    await edit(cb, *await rs.screen(agent, cb.bot))
    await cb.answer()


@router.message(ReserveInviteCode.value, F.text)
async def code_received(message: Message, agent, store, state: FSMContext):
    res = await agent.reserve.pair_code(message.text or "")
    r = res.result
    if r == "format":
        await ask_next(message, store, state, pt.CODE_FORMAT, rkb.code_prompt())
        return
    await state.clear()
    await cleanup_content(message.bot, store, message.chat.id)
    st = rs.invite_dict(res.invite) if res.invite is not None else {}
    if r == "wait":
        await message.answer(pt.CODE_WAIT)
    elif r in ("gone", "expired"):
        await message.answer(pt.CODE_GONE if r == "gone" else pt.invite_expired(st))
    elif r == "wrong":
        await ask_next(message, store, state, pt.code_wrong(res.left), rkb.code_prompt())
        await state.set_state(ReserveInviteCode.value)
    elif r == "refused":
        await edit_live(message.bot, st, pt.CODE_REFUSED, rkb.final())
        await message.answer(pt.CODE_REFUSED)
    elif r == "ok":
        await message.answer("✅ Код верный — подключаю второй сервер, итог будет в сообщении приглашения")


@router.callback_query(RsvCB.filter(F.action == "cancel"))
async def cancel(cb: CallbackQuery, callback_data: RsvCB, agent, store, state: FSMContext):
    """Кнопка несёт номер приглашения (под сообщением приглашения): не совпал с идущим — она от
    прежнего и идущее не отменяет. Кнопка раздела («⬅️ Отменить приглашение») номера не несёт — к
    идущему."""
    try:
        got = await agent.reserve.invite_cancel(str(getattr(callback_data, "pid", "") or ""))
    except ApiError as e:
        if not spoken(e):
            raise
        if e.data.get("why") != FOREIGN:
            await state.clear()
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await state.clear()
    st = rs.invite_dict(got.invite)
    await edit_live(cb.bot, st, pt.INVITE_CANCELLED if got.role == "inviter" else "ℹ️ Подключение отменено", rkb.final())
    # след «отменено» остаётся на сообщении приглашения; раздел — на живом меню (одно меню в чате)
    await edit_nav(cb, store, *await rs.screen(agent, cb.bot))
    await cb.answer("Приглашение отменено")


__all__ = ["cancel", "code_received", "invite"]
