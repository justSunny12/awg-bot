"""days.py — кнопки шага «на сколько дней»: пресеты, «✏️ Другое» — ввод, «Отмена» — к отметкам."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import PresetCB
from awgbot.bot.keyboards.broadcast.terms import HERE
from awgbot.render import chat
from awgbot.render.broadcast import days as words

KIND: Final = "bc_days"              # вид пресета
OTHER: Final = -1                    # значение пресета «✏️ Другое»
PRESETS: Final = (1, 3, 7)


def days() -> str:
    return (ui.row(*((words.preset(n), PresetCB(kind=KIND, val=n)) for n in PRESETS))
            + ui.row((chat.PRESET_OTHER, PresetCB(kind=KIND, val=OTHER)), (chat.NO, HERE)))


__all__ = ["KIND", "OTHER", "PRESETS", "days"]
