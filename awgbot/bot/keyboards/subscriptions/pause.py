"""Клавиатура выбора числа дней паузы."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import PauseCB
from awgbot.render import chat
from awgbot.render.subscriptions import pause as words

PRESETS: Final = (7, 14)


def pause_kb(profile: int, available: int) -> InlineKeyboardMarkup:
    """Нажатие ставит паузу сразу: пресеты не длиннее доступного и весь остаток последним; выбирать не из чего (один
    день) — «✏️ Другое» нет."""
    days = [d for d in PRESETS if d < available] + [available]
    return ui.rows(
        [(words.preset(d), PauseCB(action="pick", ref=profile, days=d)) for d in days],
        [(chat.PRESET_OTHER, PauseCB(action="other", ref=profile)) if available > 1 else None,
         (chat.CONFIRM_CANCEL, PauseCB(action="cancel", ref=profile))])


__all__ = ["PRESETS", "pause_kb"]
