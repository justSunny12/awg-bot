"""Кнопки ключевой фразы копий: слово «сменить» в строке и единственная кнопка экрана без фразы."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render.settings import phrase as words

KEY: Final = "phrase"
ASK: Final = SetCB(sec=terms.BACKUPS, act="do", key=KEY)


def door(label: str) -> str:
    """Слово, открывающее ввод ключевой фразы."""
    return ui.word(label, ASK)


def set_phrase() -> str:
    """Экран без фразы: одна кнопка — задать её."""
    return ui.row((words.SET_PHRASE, ASK, "primary"))


__all__ = ["ASK", "KEY", "door", "set_phrase"]
