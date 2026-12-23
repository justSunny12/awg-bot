"""Клавиатура «🔒 Заблокировать устройство?» владельца и держателя: «⬅️ Отмена» на карточку и красная «🔒
Заблокировать». Данные кнопки — те же, что в 4.2.x; исполняется она только из открытого этим экраном диалога."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB
from awgbot.render import blocks, chat


def ask_kb(device: int, cancel: ui.Cb) -> InlineKeyboardMarkup:
    """`cancel` — карточка устройства у этой роли."""
    return ui.rows([(chat.CONFIRM_CANCEL, cancel),
                    (blocks.BLOCK, BlockCB(target="dev", action="block", ref=device, kind="user"), "danger")])


__all__ = ["ask_kb"]
