"""Кнопки пользователя: слова и ряд главной, выбор устройства для настройки."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, FriendCB, HelpCB, Menu, RoutingCB
from awgbot.bot.keyboards import issue
from awgbot.render.devices import terms as device_terms
from awgbot.render.panel import client as words


def main_row(*, has_devices: bool, can_add: bool) -> str:
    """Ряд главной: выдача, когда есть что выдавать, иначе — добавить первое устройство (пока есть место)."""
    if has_devices:
        return ui.row(*issue.menu_pairs())
    return ui.row((device_terms.ADD, DeviceCB(action="add"), "primary") if can_add else None)


def devices_door(label: str) -> str:
    return ui.word(label, Menu(action="devices"))


def rf_tune(profile: int) -> str:
    """«настроить» у строки доступа через шлюзы."""
    return ui.word(words.RF_TUNE, RoutingCB(action="panel", ref=profile))


def help_menu(*, initial: bool = False, guest: bool = False) -> InlineKeyboardMarkup:
    """Выбор устройства по две платформы в ряд. `initial` — сразу после активации: вместо «⬅️ В меню» —
    «✅ Настрою сам» (меню у человека ещё нет — возвращаться некуда). `guest` — держателю: оба выхода ведут
    на его главную."""
    home = FriendCB(action="refresh") if guest else Menu(action="main")
    exit_: ui.Button
    if initial:
        exit_ = (words.HELP_SKIP, home if guest else HelpCB(platform="skip"))
    else:
        exit_ = ui.to_menu(home)
    return ui.rows(
        [(words.HELP_APPLE, HelpCB(platform="apple")), (words.HELP_ANDROID, HelpCB(platform="android"))],
        [(words.HELP_WINDOWS, HelpCB(platform="windows")), (words.HELP_MAC, HelpCB(platform="mac"))],
        exit_)


__all__ = ["devices_door", "help_menu", "main_row", "rf_tune"]
