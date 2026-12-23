"""Клавиатура «🗑 Удалить устройство?» владельца и держателя: «⬅️ Отмена» на карточку и красная «🗑 Удалить». Данные
кнопки — те же, что в 4.2.x; исполняется она только из открытого этим экраном диалога."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.render import chat
from awgbot.render.devices import terms


def ask_kb(device: int, cancel: ui.Cb) -> InlineKeyboardMarkup:
    """`cancel` — карточка устройства у этой роли."""
    return ui.rows([(chat.CONFIRM_CANCEL, cancel),
                    (terms.DELETE, DelDeviceCB(device_id=device, stage="confirm"), "danger")])


__all__ = ["ask_kb"]
