"""Ответы слоя «🗑 Удалить устройство?» владельца и держателя: красная — слева, под пальцем остаётся «Отмена». Данные
кнопки — те же, что в 4.2.x; исполняется она только из открытого этим вопросом диалога."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.render import chat
from awgbot.render.devices import terms


def answers(device: int, cancel: ui.Cb) -> str:
    return ui.row((terms.DELETE, DelDeviceCB(device_id=device, stage="confirm"), "danger"), (chat.NO, cancel))


def ask_kb(device: int, cancel: ui.Cb) -> InlineKeyboardMarkup:
    """То же прежним видом — администратору; `cancel` — карточка устройства."""
    return ui.rows([(chat.CONFIRM_CANCEL, cancel),
                    (terms.DELETE, DelDeviceCB(device_id=device, stage="confirm"), "danger")])


__all__ = ["answers", "ask_kb"]
