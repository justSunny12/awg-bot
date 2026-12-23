"""Клавиатура подтверждения передачи своего устройства другу: «⬅️ Отмена» — карточка, «👤 Передать» — не красная:
устройство не пропадает, оно остаётся в лимите владельца."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.keyboards import common
from awgbot.render.devices import transfer as words


def ask_kb(device: int) -> InlineKeyboardMarkup:
    return common.confirm(DeviceCB(action="open", device_id=device), words.DO,
                          DeviceCB(action="transfer_yes", device_id=device), danger=False)


__all__ = ["ask_kb"]
