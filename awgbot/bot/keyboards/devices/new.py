"""Клавиатуры добавления устройства пользователем: приглашение к имени с переключателем «для кого» и выходом туда,
откуда начали; «✅ Устройство создано» — ряд выдачи нового устройства, помощь и «⬅️ В меню»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, DeviceCB, HelpCB, Menu
from awgbot.bot.keyboards import issue
from awgbot.render import chat
from awgbot.render.devices import new as words
from awgbot.render.panel import client as panel


def prompt_kb(*, friend: bool, back: CancelCB) -> InlineKeyboardMarkup:
    """Переключатель на другого адресата и «✖️ Отмена» на `back`."""
    toggle = (words.FOR_ME, DeviceCB(action="add_self")) if friend else (words.FOR_FRIEND, DeviceCB(action="add_friend"))
    return ui.rows(toggle, (chat.CANCEL, back))


def created_kb(device: int) -> InlineKeyboardMarkup:
    return ui.rows(issue.device_row(device), [(panel.HELP, HelpCB(platform="root")), ui.to_menu(Menu(action="main"))])


__all__ = ["created_kb", "prompt_kb"]
