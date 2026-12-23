"""Клавиатура дней продления: пресеты, «✏️ Другое» — ввод; «⬅️ Назад» — к адресатам, «✖️ Отмена» — из объявления."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BroadcastCB, PresetCB
from awgbot.render import chat
from awgbot.render.broadcast import days as words

KIND: Final = "bc_days"              # вид пресета
OTHER: Final = -1                    # значение пресета «✏️ Другое»
PRESETS: Final = (1, 3, 7)


def days() -> InlineKeyboardMarkup:
    return ui.rows(
        [(words.preset(d), PresetCB(kind=KIND, val=d)) for d in PRESETS],
        (chat.PRESET_OTHER, PresetCB(kind=KIND, val=OTHER)),
        [ui.back(BroadcastCB(action="targets")), (chat.CANCEL, BroadcastCB(action="cancel"))])


__all__ = ["KIND", "OTHER", "PRESETS", "days"]
