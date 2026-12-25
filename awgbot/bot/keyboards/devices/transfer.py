"""Ответы слоя передачи своего устройства другу («🔀 Передать» — не красная: устройство не пропадает, оно остаётся в
лимите владельца) и кнопки переноса администратором."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, ReassignCB
from awgbot.bot.keyboards import common
from awgbot.render import chat
from awgbot.render.devices import transfer as words


SCREEN: Final = "move"               # имя списка профилей у листания и памяти страниц; параметр — номер устройства
GO: Final = "go"                     # перенести; мест нет — вопрос про слот
WITH_SLOT: Final = "slot_yes"        # перенести вместе с местом


def answers(device: int, cancel: ui.Cb) -> str:
    return ui.row((words.DO, DeviceCB(action="transfer_yes", device_id=device)), (chat.NO, cancel))


def to(device: int, profile: int, name: str) -> str:
    """Профиль, куда можно перенести."""
    return ui.word(f"👤 {name}", ReassignCB(device_id=device, client_id=profile, stage=GO))


def turns(device: int, cur: int, total: int) -> str:
    return common.turns(SCREEN, device, cur, total, DeviceCB(action="reassign", device_id=device))


def slot(device: int, profile: int) -> str:
    """Мест у профиля нет: перенос с местом или обратно к выбору."""
    return ui.row((words.SLOT_MOVE, ReassignCB(device_id=device, client_id=profile, stage=WITH_SLOT)),
                  (chat.NO, DeviceCB(action="reassign", device_id=device)))


__all__ = ["GO", "SCREEN", "WITH_SLOT", "answers", "slot", "to", "turns"]
