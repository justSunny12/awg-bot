"""help.py — выбор платформы: рядами в тексте «❓ Как подключить» и клавиатурой под приветствием после активации."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import HelpCB
from awgbot.bot.keyboards.guide import route
from awgbot.render.panel import client as words

_PLATFORMS: Final = ([(words.HELP_APPLE, HelpCB(platform="apple")), (words.HELP_ANDROID, HelpCB(platform="android"))],
                     [(words.HELP_WINDOWS, HelpCB(platform="windows")), (words.HELP_MAC, HelpCB(platform="mac"))])


def rows() -> str:
    return "".join(ui.row(*pair) for pair in _PLATFORMS)


def initial_kb(*, guest: bool) -> InlineKeyboardMarkup:
    """Сразу после активации: выход — «✅ Настрою сам», на главную роли."""
    return ui.rows(*_PLATFORMS, (words.HELP_SKIP, route.menu(True) if guest else HelpCB(platform="skip")))


__all__ = ["initial_kb", "rows"]
