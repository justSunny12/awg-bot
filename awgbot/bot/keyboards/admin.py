"""Клавиатуры администратора: главная."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BroadcastCB, Menu, RoutingCB, SetCB
from awgbot.bot.keyboards.client import issue_row
from awgbot.render.panel import admin as words


def admin_main(*, rf_visible: bool, profile: int) -> InlineKeyboardMarkup:
    """Выдача своим устройствам — первой строкой, как у пользователя; свои устройства и свой доступ через шлюзы
    (когда он виден), профили и новый профиль, объявление и шлюзы, настройки последним рядом. «🛰 Шлюзы» — всегда:
    это и вход к развёртыванию доступа через шлюзы, и к его включению, других входов нет. Перечитать замер —
    ссылкой «обновлено … 🔄» в тексте, кнопки нет."""
    return ui.rows(
        issue_row(),
        [(words.MY_DEVICES, Menu(action="devices")),
         (words.MY_RF, RoutingCB(action="panel", ref=profile)) if rf_visible else None],
        [(words.PROFILES, Menu(action="clients")), (words.ADD_PROFILE, Menu(action="add_client"))],
        [(words.BROADCAST, BroadcastCB(action="pick")), (words.GATEWAYS, SetCB(sec="rt"))],
        (words.SETTINGS, SetCB(sec="root")))


__all__ = ["admin_main"]
