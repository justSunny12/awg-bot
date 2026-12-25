"""Кнопки главной пользователя и гостя: слова и ряд выдачи."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, FriendCB, Menu, RoutingCB
from awgbot.bot.keyboards import issue
from awgbot.render import issue as issue_words
from awgbot.render.devices import terms as device_terms
from awgbot.render.panel import client as words
from awgbot.render.panel import holder as holder_words


def main_row(*, has_devices: bool, can_add: bool) -> str:
    """Ряд главной: выдача, когда есть что выдавать, иначе — добавить первое устройство (пока есть место)."""
    if has_devices:
        return ui.row(*issue.menu_pairs())
    return ui.row((device_terms.ADD, DeviceCB(action="add"), "primary") if can_add else None)


def devices_door(label: str) -> str:
    return ui.word(label, Menu(action="devices"))


def guest_row() -> str:
    """Выдача гостя: устройство одно — сразу, иначе выбор."""
    return ui.row((issue_words.LINK, FriendCB(action="gen_link")), (issue_words.QR, FriendCB(action="gen_qr")),
                  (issue_words.FILE, FriendCB(action="gen_file")))


def held_door(left: int) -> str:
    """Счёт переданных, чей расход на главную не поместился, — дверью в список."""
    return ui.word(holder_words.more(left), FriendCB(action="list"))


def rf_tune(profile: int) -> str:
    """«настроить» у строки доступа через шлюзы."""
    return ui.word(words.RF_TUNE, RoutingCB(action="panel", ref=profile))


__all__ = ["devices_door", "guest_row", "held_door", "main_row", "rf_tune"]
