"""Клавиатуры держателя переданных устройств: его главная."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import FriendCB, RoutingCB
from awgbot.render import issue
from awgbot.render.panel import client as words


def holder_main(*, has_devices: bool, rf_visible: bool, profile: int) -> InlineKeyboardMarkup:
    """Главная держателя: ряд выдачи (одно устройство — сразу выдача, иначе выбор), устройства и доступ через
    шлюзы (только выданный владельцу), помощь. Ничего не держит — только помощь: выдавать нечего, а добавлять и
    передавать устройства держатель не может."""
    help_: ui.Button = (words.HELP, FriendCB(action="help"))
    if not has_devices:
        return ui.rows(help_)
    rf: ui.Button | None = (words.RF_BUTTON, RoutingCB(action="panel", ref=profile)) if rf_visible else None
    return ui.rows(
        [(issue.LINK, FriendCB(action="gen_link")), (issue.QR, FriendCB(action="gen_qr")),
         (issue.FILE, FriendCB(action="gen_file"))],
        [(words.DEVICES, FriendCB(action="list")), rf],
        help_)


__all__ = ["holder_main"]
