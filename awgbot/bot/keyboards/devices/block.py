"""Ответы слоя «🔒 Заблокировать устройство?» владельца и держателя. Данные кнопки — те же, что в 4.2.x; исполняется она
только из открытого этим слоем диалога."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB
from awgbot.render import blocks, chat


def answers(device: int, cancel: ui.Cb) -> str:
    return ui.row((blocks.BLOCK, BlockCB(target="dev", action="block", ref=device, kind="user")), (chat.NO, cancel))


__all__ = ["answers"]
