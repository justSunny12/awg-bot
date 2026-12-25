"""Ответы слоя «🗑 Удалить устройство?» владельца, держателя и администратора: красная — слева, под пальцем остаётся «Отмена». Данные
кнопки — те же, что в 4.2.x; исполняется она только из открытого этим вопросом диалога."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.render import chat
from awgbot.render.devices import terms


def answers(device: int, cancel: ui.Cb) -> str:
    return ui.row((terms.DELETE, DelDeviceCB(device_id=device, stage="confirm"), "danger"), (chat.NO, cancel))


__all__ = ["answers"]
