"""Клавиатуры мастера нового профиля: пресеты устройств и трафика с «✖️ Отмена» на главную, сроки — общим рядом
раздела и «∞» (если бессрочная есть среди видов установки)."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, PeriodCB
from awgbot.bot.keyboards.presets import DEVS_PRESETS, TRAFFIC_PRESETS, presets_kb
from awgbot.bot.keyboards.profiles import kinds as kinds_kb
from awgbot.render import chat
from awgbot.render.profiles import kinds as kinds_words

CREATE: Final = "create"              # контекст кнопок срока мастера (`PeriodCB.ctx`)


def new_profile_devs_kb() -> InlineKeyboardMarkup:
    return presets_kb("new_devs", 0, DEVS_PRESETS, CancelCB(kind="main"))


def new_profile_traffic_kb() -> InlineKeyboardMarkup:
    return presets_kb("new_traffic", 0, TRAFFIC_PRESETS, CancelCB(kind="main"))


def period_kb(kinds: Sequence[tuple[str, str]]) -> InlineKeyboardMarkup:
    """Сроки мастера — виды установки `(вид, подпись)` в её порядке; бессрочная — отдельным рядом «∞»."""
    forever = any(k == kinds_kb.NEVER for k, _ in kinds)
    return ui.rows(*kinds_kb.terms(kinds, CREATE, 0, keep=True),
                   (kinds_words.FOREVER, PeriodCB(kind=kinds_kb.NEVER, ctx=CREATE, ref=0, keep=0)) if forever else None,
                   (chat.CANCEL, CancelCB(kind="main")))


__all__ = ["CREATE", "new_profile_devs_kb", "new_profile_traffic_kb", "period_kb"]
