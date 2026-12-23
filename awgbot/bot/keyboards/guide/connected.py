"""connected.py — «📶 Подключаемся»: «⬅️ Назад» к способу выдачи того же устройства; после iPhone / iPad —
«🎛 VPN в шторку»; выход."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.keyboards.guide import route
from awgbot.render.guide import connected as words


def connected_kb(device: int, variant: str, *, guest: bool) -> InlineKeyboardMarkup:
    return ui.rows(ui.back(GuideCB(guide=variant, step=1, dev=device)),
                   (words.TOGGLE, GuideCB(guide=route.TOGGLE, step=0)) if variant == route.CONNECT_APPLE else None,
                   route.to_menu(guest))


__all__ = ["connected_kb"]
