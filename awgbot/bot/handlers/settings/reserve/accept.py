"""accept.py — принятие приглашения (принявший) над клиентом агента: «📥 Принять приглашение» —
приглашение строки (Т-Р3), проверки (Т-Р4), диалог (Т-Р5) с тумблером РФ-доступа, «🛟 Подключиться» —
линк на ключах приглашения и живое сообщение с ходом (Т-Р6); код для администратора второго сервера
правит канал.

Строка приглашения несёт закрытый ключ линка: сообщение с ней удаляется сразу, сама строка живёт только
в данных диалога и уходит агенту аргументом (разбор — чтением, подключение — действием; в журнал
действий аргументы не пишутся).
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.asking import ask_next
from awgbot.bot.handlers.common import call, cleanup_content, edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.states import ReserveAcceptToken
from awgbot.bot.texts.reserve import pairing as pt
from awgbot.proto.errors import ApiError

from .._router import router


@router.callback_query(RsvCB.filter(F.action == "accept"))
async def accept_ask(cb: CallbackQuery, store, state: FSMContext):
    await state.set_state(ReserveAcceptToken.value)
    await ask_next(cb.message, store, state, pt.ACCEPT_PROMPT, rkb.code_prompt())
    await cb.answer()


async def _dialog(agent, token: str, rf_on: bool):
    info = await agent.reserve.accept_check(token)
    # имя второго сервера приглашение не несёт (оно придёт по каналу) — в диалоге он «второй сервер»
    text = pt.accept_dialog("", f"{info.host}:{info.port}", info.version, rf_via_mine=rf_on,
                            has_gateway=info.has_gateway, warn=list(info.warn), ask_version=info.ask_version)
    return text, rkb.accept_dialog(rf_on, has_gateway=info.has_gateway)


@router.message(ReserveAcceptToken.value, F.text)
async def token_received(message: Message, agent, store, state: FSMContext):
    token = (message.text or "").strip()
    try:
        await message.delete()                            # строка несёт закрытый ключ линка — в чате не держим
    except Exception:                                     # noqa: BLE001
        pass
    try:
        text, markup = await _dialog(agent, token, True)
    except ApiError as e:
        if not spoken(e):
            raise
        await ask_next(message, store, state, f"⚠️ {ui.toast_cap(e)}", rkb.code_prompt())
        return
    await state.update_data(token=token, rf=True)
    await cleanup_content(message.bot, store, message.chat.id)
    await ask_next(message, store, state, text, markup)


@router.callback_query(RsvCB.filter(F.action == "rf"))
async def rf_toggle(cb: CallbackQuery, agent, state: FSMContext):
    data = await state.get_data()
    token = str(data.get("token") or "")
    if not token:
        await cb.answer("Диалог устарел — начни заново", show_alert=True)
        return
    rf_on = not bool(data.get("rf", True))
    await state.update_data(rf=rf_on)
    try:
        text, markup = await _dialog(agent, token, rf_on)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await edit(cb, text, markup)
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "connect"))
async def connect(cb: CallbackQuery, agent, store, state: FSMContext):
    data = await state.get_data()
    token = str(data.get("token") or "")
    if not token:
        await cb.answer("Диалог устарел — начни заново", show_alert=True)
        return
    try:
        got = await agent.reserve.accept_go(token, bool(data.get("rf", True)))
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await state.clear()
    await edit(cb, pt.connecting(got.host), rkb.accept_message())
    # диалог принятия был служебным сообщением; теперь это живое сообщение хода — «⬅️ В меню»
    # и /start его стирать не должны
    await call(store.remove_content_msg_id, cb.message.chat.id, cb.message.message_id)
    # запомнить сообщение и поднять клиент канала пары (сразу в путь)
    await agent.reserve.invite_message_put(cb.message.chat.id, cb.message.message_id)
    await cb.answer()


__all__ = ["accept_ask", "connect", "rf_toggle", "token_received"]
