"""help.py — выбор платформы: рядами в тексте «❓ Как подключить» и клавиатурой под приветствием после активации."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import HelpCB
from awgbot.bot.keyboards.guide import route
from awgbot.render.panel import client as words

_PLATFORMS: Final = (((words.HELP_APPLE, "apple"), (words.HELP_ANDROID, "android")),
                     ((words.HELP_WINDOWS, "windows"), (words.HELP_MAC, "mac")))


def _rows(device: int = 0, kind: str = "") -> list[list[tuple[str, ui.Cb]]]:
    return [[(label, route.platform(name, device, kind)) for label, name in pair] for pair in _PLATFORMS]


def rows(device: int = 0, kind: str = "") -> str:
    """Ряды платформ; `device`, `kind` — у чьего устройства открыт гайд и чем уже выдан код."""
    return "".join(ui.row(*pair) for pair in _rows(device, kind))


def initial_kb(*, guest: bool) -> InlineKeyboardMarkup:
    """Сразу после активации: выход — «✅ Настрою сам», на главную роли."""
    return ui.rows(*_rows(), (words.HELP_SKIP, route.menu(True) if guest else HelpCB(platform="skip")))


__all__ = ["initial_kb", "rows"]
