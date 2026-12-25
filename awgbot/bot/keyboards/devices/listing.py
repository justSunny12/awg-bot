"""Кнопки «📱 Устройства» пользователя и гостя в тексте экрана: двери в карточки, листание, «➕ Устройство»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, FriendCB, Menu
from awgbot.bot.keyboards import common
from awgbot.render.devices import terms

SCREEN: Final = "devs"              # имя списка у листания и памяти страниц: одно у пользователя и гостя — чаты разные
FROM_LIST: Final = 1                # «➕ Устройство» из списка: «✖️ Отмена» ввода имени вернёт в список (4.2.x — тоже 1)


def door(label: str, device: int, *, guest: bool) -> str:
    return ui.word(label, FriendCB(action="open", device_id=device) if guest else DeviceCB(action="open", device_id=device))


def turns(cur: int, total: int, *, guest: bool) -> str:
    return common.turns(SCREEN, 0, cur, total, FriendCB(action="list") if guest else Menu(action="devices"))


def add(*, first: bool) -> str:
    """«➕ Устройство»; `first` — единственное действие пустого списка."""
    cb = DeviceCB(action="add", device_id=FROM_LIST)
    return ui.row((terms.ADD, cb, "primary") if first else (terms.ADD, cb))


__all__ = ["FROM_LIST", "SCREEN", "add", "door", "turns"]
