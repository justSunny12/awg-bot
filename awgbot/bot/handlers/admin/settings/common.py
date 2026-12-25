"""common.py — панель под экранами настроек."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot.keyboards.bar import bar
from awgbot.bot.middleware import ADMIN


def under(gateways: bool, *, at_root: bool = False) -> InlineKeyboardMarkup:
    got = bar(ADMIN, "settings", gateways=gateways, at_root=at_root)
    assert got is not None
    return got


__all__ = ["under"]
