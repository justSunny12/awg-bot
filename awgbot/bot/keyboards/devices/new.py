"""Кнопки добавления устройства пользователем: переключатель «для кого» в слое имени; «✅ Устройство создано» — ряд
выдачи нового устройства, гайд (у пользователя) и выход на главную."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, DeviceCB, Menu
from awgbot.bot.keyboards import issue
from awgbot.bot.keyboards.guide import route
from awgbot.bot.keyboards.profiles.terms import cancel
from awgbot.render.devices import new as words
from awgbot.render.panel import client as panel


def whom(*, friend: bool) -> str:
    """Ряд переключателя: на другого адресата."""
    return ui.row((words.FOR_ME, DeviceCB(action="add_self")) if friend
                  else (words.FOR_FRIEND, DeviceCB(action="add_friend")))


def created_kb(device: int) -> InlineKeyboardMarkup:
    return ui.rows(issue.device_row(device), (panel.HELP, route.root(device)), ui.home(Menu(action="main")))


def admin_created_kb(device: int) -> InlineKeyboardMarkup:
    """«✅ Устройство создано» у администратора — без помощи: у него она никуда не ведёт."""
    return ui.rows(issue.device_row(device), ui.home(Menu(action="main")))


def slot(profile: int) -> str:
    """Мест у профиля нет: слот добавит само заведение."""
    return ui.row((words.SLOT_ADD, ClientCB(action="add_device_slot", client_id=profile)), cancel(profile))


__all__ = ["admin_created_kb", "created_kb", "slot", "whom"]
