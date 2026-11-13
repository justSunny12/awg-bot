"""views.py — кнопки раздела «🛟 Резерв» над клиентом агента: экран роли администратора второго
сервера разделом карточки («🛰 Для «…»»), «🆘 Аварийный код», вопрос «🔄 Сменить код», «✏️ Ввести код»
под сообщением приглашения.

Экраны читают модуль резерва агента (bot/screens/reserve). Остальные кнопки раздела — на прежнем слое
(card, invite, accept, dns): вокруг каждого действия резерва прежний слой делает своё (канал пары,
сообщения в чат, письмо), строку DNS-записи и блок голосов карточки сборщики пишут при чтении, а ключ
рычага возврата читает одно тело резерва.

Обработчики регистрируются импортом из card.py на прежнем месте роутера настроек: фильтры
(`RsvCB` по действию) с соседними не пересекаются.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.asking import ask_next
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.states import ReserveInviteCode
from awgbot.bot.texts.reserve import pairing as pt, section as st_t

from .._router import router


@router.callback_query(RsvCB.filter(F.action == "role"))
async def role_screen(cb: CallbackQuery, agent):
    """Общий администратор обоих серверов: экран роли «🛰 Для «Alpha»» — разделом карточки."""
    await edit(cb, *await rs.peer_admin_parts(agent, in_card=True))
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "emerg"))
async def emergency(cb: CallbackQuery, agent):
    await edit(cb, *await rs.emergency_parts(agent))
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "new_code"))
async def new_code_ask(cb: CallbackQuery, agent):
    e = await agent.reserve.emergency()
    if not e.paired:
        await cb.answer("Резерва нет", show_alert=True)
        return
    await edit(cb, st_t.new_code_dialog(e.peer_name), rkb.confirm_new_code())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "code"))
async def code_ask(cb: CallbackQuery, callback_data: RsvCB, agent, store, state: FSMContext):
    """«✏️ Ввести код»: кнопка несёт номер приглашения (под его сообщением) — не совпал с идущим, она от
    прежнего; без номера — к идущему."""
    found = await agent.reserve.pairing()
    pid = str(getattr(callback_data, "pid", "") or "")
    if pid and found.id != pid:
        await cb.answer(pt.CODE_GONE, show_alert=True)     # кнопка под сообщением прежнего приглашения
        return
    if found.wait == "gone":
        await cb.answer(pt.CODE_GONE, show_alert=True)
        return
    if found.wait == "wait":
        await cb.answer(pt.CODE_WAIT, show_alert=True)
        return
    await state.set_state(ReserveInviteCode.value)
    await state.update_data(rsv_pid=callback_data.pid)
    await ask_next(cb.message, store, state, pt.CODE_PROMPT, rkb.code_prompt())
    await cb.answer()


__all__ = ["code_ask", "emergency", "new_code_ask", "role_screen"]
