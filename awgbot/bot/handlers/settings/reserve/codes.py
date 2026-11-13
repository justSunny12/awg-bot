"""codes.py — «🆘 Аварийный код» над клиентом агента: «🔑 Показать код», «✉️ Отправить на e-mail» под
сообщением с кодом и «🔄 Сменить код» после вопроса (Т-Р18).

Код отдаёт действие модуля резерва тому, кто нажал (администратору), — бот шлёт сообщение с кодом в чат
нажатия и, когда оно ушло, отмечает показ отдельным действием. Регистрируются импортом из card.py на
прежнем месте роутера настроек.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import common as kc
from awgbot.bot.screens import reserve as rs
from awgbot.bot.texts.reserve import notices
from awgbot.proto.errors import ApiError

from .._router import router
from . import codemsg


async def _send(cb: CallbackQuery, agent, code: str, email: bool, why: str = "") -> None:
    """Сообщение с кодом в чат нажатия; ушло — показ отмечен, через 10 минут сообщение удаляется."""
    sent = await codemsg.post(cb.bot, cb.message.chat.id, code, email=email, why=why)
    if sent is None:
        return
    await agent.reserve.code_shown()
    codemsg.forget_later(cb.bot, sent)


@router.callback_query(RsvCB.filter(F.action == "show_code"))
async def show_code(cb: CallbackQuery, agent):
    try:
        got = await agent.reserve.code_show()
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await _send(cb, agent, got.code, got.email)
    await cb.answer("Код отправлен отдельным сообщением")


@router.callback_query(RsvCB.filter(F.action == "code_mail"))
async def code_mail(cb: CallbackQuery, agent):
    """«✉️ Отправить на e-mail» под сообщением с кодом: письмо на подключённый ящик,
    сообщение дописывается адресом; кнопка снимается (срок удаления сообщения прежний)."""
    try:
        got = await agent.reserve.code_mail()
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await edit(cb, notices.code_issued(got.code) + "\n\n" + notices.code_mailed(got.addr), kc.hide_only())
    await cb.answer("Отправлено на e-mail")


@router.callback_query(RsvCB.filter(F.action == "new_code_yes"))
async def new_code(cb: CallbackQuery, agent):
    try:
        got = await agent.reserve.code_renew()
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await _send(cb, agent, got.code, got.email, got.why)
    await cb.answer("Ключ переезда и код сменены")
    await edit(cb, *await rs.emergency_parts(agent))


__all__ = ["code_mail", "new_code", "show_code"]
