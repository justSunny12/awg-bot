"""help.py — «❓ Как подключить»: выбор платформы с главной пользователя, из уведомления и с главной гостя; «✅ Настрою
сам» приветствия после активации — главная на месте приветствия."""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import media
from awgbot.bot.callbacks import FriendCB, HelpCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.guide import common
from awgbot.bot.keyboards import client as client_kb
from awgbot.bot.store import Db
from awgbot.render.guide import help as words


async def on_help(cb: CallbackQuery, state: FSMContext, db: Db, role: str = "", **_: Any) -> None:
    """Выбор платформы на месте нажатого; прежний диалог закрыт."""
    await state.clear()
    await media.screen(cb, db, words.HEAD, client_kb.help_menu(guest=common.guest(role)), same=True)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="guide.help")
    router.callback_query(HelpCB.filter(F.platform == "root"))(on_help)
    router.callback_query(FriendCB.filter(F.action == "help"))(on_help)
    router.callback_query(HelpCB.filter(F.platform == "skip"))(home.on_menu_main)
    return router


__all__ = ["make_router", "on_help"]
