"""peerscreen.py — экран роли администратора второго сервера (Т-РН1) над клиентом агента: /start, любой
текст, «🔄 Обновить».

Экран — чтение модуля резерва (`reserve.peer_admin`, bot/screens/reserve); /start ещё и отмечает, что
этот аккаунт открыл бот (`reserve.peer_admin_opened` от его имени: писать первым боту можно только
тому, кто его открыл). Данные этого сервера роль не пишет.

Обработчики регистрируются на роутере роли (peerroutes.role) импортом из peeradmin.py — на прежнем
месте: /start раньше общего ответа на текст.
"""
from __future__ import annotations

from aiogram import F
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from awgbot.bot.callbacks import PeerCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.handlers.peerroutes import role as router
from awgbot.bot.screens import reserve as rs


@router.message(CommandStart())
async def start(message: Message, agent):
    await agent.reserve.peer_admin_opened()                # писать можно этому аккаунту
    text, markup = await rs.peer_admin_parts(agent, in_card=False)
    await message.answer(text, reply_markup=markup)


@router.message(F.text)
async def any_text(message: Message, agent):
    text, markup = await rs.peer_admin_parts(agent, in_card=False)
    await message.answer(text, reply_markup=markup)


@router.callback_query(PeerCB.filter(F.action == "refresh"))
async def refresh(cb: CallbackQuery, agent, role: str = "peer_admin"):
    await edit(cb, *await rs.peer_admin_parts(agent, in_card=role == "admin"))
    await cb.answer("Обновлено")


__all__ = ["any_text", "refresh", "start"]
