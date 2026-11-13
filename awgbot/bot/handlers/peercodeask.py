"""peercodeask.py — кнопки окна аварийного кода в роли администратора второго сервера над клиентом агента:
«🔑 Ввести аварийный код» (приглашение Т-РН2, только пока приём открыт), «⬅️ Отмена» и команда вместо
кода (ввод закрыт, на месте — экран роли; попытка не в счёт).

Приглашение и экран роли — чтения модуля резерва (`reserve.code_prompt`, `reserve.peer_admin`). Сам код
принимает peercode.py прежним слоем: после проверки процесс открытия запускает исполнитель действий
резерва. Обработчики регистрируются на роутере ввода кода (peerroutes.code) импортом из peercode.py —
команда раньше кода текстом.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot.callbacks import PeerCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.handlers.peerroutes import code as router
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.states import PeerCode
from awgbot.bot.texts.reserve import peeradmin as pt


@router.message(PeerCode.value, F.text.startswith("/"))
async def code_command(message: Message, state: FSMContext, agent):
    """Команда вместо кода (/start, передумал): ввод закрыт, экран роли — попытка не в счёт."""
    await state.clear()
    text, markup = await rs.peer_admin_parts(agent, in_card=False)
    await message.answer(text, reply_markup=markup)


@router.callback_query(PeerCB.filter(F.action == "code"))
async def code_start(cb: CallbackQuery, state: FSMContext, agent):
    found = await agent.reserve.code_prompt()
    if not found.open:
        await cb.answer("Приём кода закрыт — переезд не нужен или идёт сам", show_alert=True)
        return
    await state.set_state(PeerCode.value)
    await edit(cb, pt.code_prompt(rs.code_prompt_dict(found)), rkb.peer_code_cancel())   # на месте экрана роли
    await state.update_data(prompt=[cb.message.chat.id, cb.message.message_id])
    await cb.answer()


@router.callback_query(PeerCB.filter(F.action == "code_cancel"))
async def code_cancel(cb: CallbackQuery, state: FSMContext, agent, role: str = "peer_admin"):
    await state.clear()
    await edit(cb, *await rs.peer_admin_parts(agent, in_card=role == "admin"))
    await cb.answer()


__all__ = ["code_cancel", "code_command", "code_start"]
