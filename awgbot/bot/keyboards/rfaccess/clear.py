"""clear.py — подтверждение очистки своих сайтов: «⬅️ Отмена» — в список, «🗑 Удалить все»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.keyboards.common import confirm
from awgbot.render.rfaccess import clear as words


def clear_kb(profile: int) -> InlineKeyboardMarkup:
    return confirm(RoutingCB(action="sites", ref=profile), words.DO, RoutingCB(action="clear_yes", ref=profile))


__all__ = ["clear_kb"]
