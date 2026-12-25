"""Кнопки добавления устройства пользователем: переключатель «для кого» в слое имени; «✅ Устройство создано» — ряд выдачи нового устройства, помощь (у пользователя) и «⬅️ В меню»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, DeviceCB, HelpCB, Menu
from awgbot.bot.keyboards import issue
from awgbot.render import chat
from awgbot.render.devices import new as words
from awgbot.render.panel import client as panel


def whom(*, friend: bool) -> str:
    """Ряд переключателя: на другого адресата."""
    return ui.row((words.FOR_ME, DeviceCB(action="add_self")) if friend
                  else (words.FOR_FRIEND, DeviceCB(action="add_friend")))


def created_kb(device: int) -> InlineKeyboardMarkup:
    return ui.rows(issue.device_row(device), [(panel.HELP, HelpCB(platform="root")), ui.to_menu(Menu(action="main"))])


def admin_created_kb(device: int) -> InlineKeyboardMarkup:
    """«✅ Устройство создано» у администратора — без помощи: у него она никуда не ведёт."""
    return ui.rows(issue.device_row(device), [ui.to_menu(Menu(action="main"))])


def slot_kb(profile: int) -> InlineKeyboardMarkup:
    """Мест у профиля нет: «⬅️ Отмена» — карточка профиля, «➕ Слот и добавить» — место и вопрос имени."""
    return ui.rows([(chat.CONFIRM_CANCEL, ClientCB(action="open", client_id=profile)),
                    (words.SLOT_ADD, ClientCB(action="add_device_slot", client_id=profile))])


__all__ = ["admin_created_kb", "created_kb", "slot_kb", "whom"]
