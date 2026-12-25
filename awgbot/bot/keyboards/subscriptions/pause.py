"""Ряды слоя «⏸️ Пауза — на сколько дней?»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import PauseCB
from awgbot.render import chat
from awgbot.render.subscriptions import pause as words

PRESETS: Final = (7, 14)


def days_rows(profile: int, available: int, cancel: ui.Cb) -> str:
    """Нажатие ставит паузу сразу: пресеты не длиннее доступного и весь остаток последним; выбирать не из чего (один
    день) — «✏️ Другое» нет."""
    days = [d for d in PRESETS if d < available] + [available]
    return (ui.row(*((words.preset(d), PauseCB(action="pick", ref=profile, days=d)) for d in days))
            + ui.row((chat.PRESET_OTHER, PauseCB(action="other", ref=profile)) if available > 1 else None, (chat.NO, cancel)))


__all__ = ["PRESETS", "days_rows"]
