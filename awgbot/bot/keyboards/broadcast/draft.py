"""Клавиатура превью объявления: «⬅️ Отмена» и «📢 Отправить»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.keyboards.common import confirm
from awgbot.render.broadcast import draft as words


def preview() -> InlineKeyboardMarkup:
    return confirm(BroadcastCB(action="cancel"), words.SEND, BroadcastCB(action="send"), danger=False)


__all__ = ["preview"]
