"""Клавиатуры пользователя: главная и выбор устройства для настройки."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, FriendCB, HelpCB, Menu, RoutingCB
from awgbot.render.devices import terms as device_terms
from awgbot.render.panel import client as words


def issue_row() -> list[ui.Button]:
    """Ряд выдачи с главной: при одном устройстве — сразу выдача, иначе выбор."""
    return [(words.ISSUE_LINK, Menu(action="gen_link")), (words.ISSUE_QR, Menu(action="gen_qr")),
            (words.ISSUE_FILE, Menu(action="gen_file"))]


def client_main(*, has_devices: bool, rf_visible: bool, profile: int, can_add: bool) -> InlineKeyboardMarkup:
    """Главная пользователя: ряд выдачи (когда есть что выдавать), устройства и добавление (пока есть место),
    доступ через шлюзы (только выданный) и подписка, помощь. Без доступа через шлюзы подписка и помощь — одним
    рядом."""
    add: ui.Button | None = (device_terms.ADD, DeviceCB(action="add")) if can_add else None
    sub: ui.Button = (words.SUBSCRIPTION, Menu(action="info"))
    help_: ui.Button = (words.HELP, HelpCB(platform="root"))
    rf: ui.Button = (words.RF_BUTTON, RoutingCB(action="panel", ref=profile))
    return ui.rows(
        issue_row() if has_devices else None,
        [(words.DEVICES, Menu(action="devices")), add] if has_devices else [add],
        [rf, sub] if rf_visible else [sub, help_],
        help_ if rf_visible else None)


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


__all__ = ["client_main", "help_menu", "issue_row"]
