"""Кнопки «📦 Без владельца» в тексте экрана: дверь в карточку устройства и листание."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, Menu
from awgbot.bot.keyboards import common

SCREEN: Final = "unassigned"         # имя списка: у кнопок листания, памяти страниц и входа в список — одно


def door(device: int, label: str) -> str:
    return ui.word(label, DeviceCB(action="open", device_id=device))


def turns(cur: int, total: int) -> str:
    return common.turns(SCREEN, 0, cur, total, Menu(action=SCREEN))


__all__ = ["SCREEN", "door", "turns"]
