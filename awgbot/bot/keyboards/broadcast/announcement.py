"""announcement.py — «✖️ Отмена» объявления под приглашениями и ответами на черновик: выход из объявления, а не
возврат на экран (`bc:cancel`)."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BroadcastCB
from awgbot.render import chat


def cancel() -> InlineKeyboardMarkup:
    return ui.rows((chat.CANCEL, BroadcastCB(action="cancel")))


__all__ = ["cancel"]
