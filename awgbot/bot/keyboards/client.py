"""Клавиатуры пользователя: главная."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, HelpCB, Menu, RoutingCB
from awgbot.render.panel import client as words


def issue_row() -> list[ui.Button]:
    """Ряд выдачи с главной: при одном устройстве — сразу выдача, иначе выбор."""
    return [(words.ISSUE_LINK, Menu(action="gen_link")), (words.ISSUE_QR, Menu(action="gen_qr")),
            (words.ISSUE_FILE, Menu(action="gen_file"))]


def client_main(*, has_devices: bool, rf_visible: bool, profile: int, can_add: bool) -> InlineKeyboardMarkup:
    """Главная пользователя: ряд выдачи (когда есть что выдавать), устройства и добавление (пока есть место),
    доступ через шлюзы (только выданный) и подписка, помощь. Без доступа через шлюзы подписка и помощь — одним
    рядом."""
    add: ui.Button | None = (words.ADD_DEVICE, DeviceCB(action="add")) if can_add else None
    sub: ui.Button = (words.SUBSCRIPTION, Menu(action="info"))
    help_: ui.Button = (words.HELP, HelpCB(platform="root"))
    rf: ui.Button = (words.RF_BUTTON, RoutingCB(action="panel", ref=profile))
    return ui.rows(
        issue_row() if has_devices else None,
        [(words.DEVICES, Menu(action="devices")), add] if has_devices else [add],
        [rf, sub] if rf_visible else [sub, help_],
        help_ if rf_visible else None)


__all__ = ["client_main", "issue_row"]
