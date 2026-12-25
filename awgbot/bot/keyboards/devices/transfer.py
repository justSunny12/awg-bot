"""Ответы слоя передачи своего устройства другу («🔀 Передать» — не красная: устройство не пропадает, оно остаётся в
лимите владельца) и клавиатуры переноса администратором."""
from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, ReassignCB
from awgbot.render import chat
from awgbot.render.devices import transfer as words


def answers(device: int, cancel: ui.Cb) -> str:
    return ui.row((words.DO, DeviceCB(action="transfer_yes", device_id=device)), (chat.NO, cancel))


def move_kb(device: int, targets: Sequence[tuple[int, str]]) -> InlineKeyboardMarkup:
    """Профили, куда устройство можно перенести, по одному в ряд; «⬅️ Назад» — карточка."""
    return ui.rows(*[(name, ReassignCB(device_id=device, client_id=p, stage="go")) for p, name in targets],
                   ui.back(DeviceCB(action="open", device_id=device)))


def slot_kb(device: int, profile: int) -> InlineKeyboardMarkup:
    """Мест у профиля нет: «⬅️ Отмена» — карточка, «➕ Слот и перенести» — перенос с местом."""
    return ui.rows([(chat.CONFIRM_CANCEL, DeviceCB(action="open", device_id=device)),
                    (words.SLOT_MOVE, ReassignCB(device_id=device, client_id=profile, stage="slot_yes"))])


__all__ = ["answers", "move_kb", "slot_kb"]
