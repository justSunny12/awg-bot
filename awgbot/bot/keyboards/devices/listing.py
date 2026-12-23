"""Клавиатуры «📱 Устройства» пользователя и гостя: кнопка на устройство (порядок и подписи даёт раздел), листание,
у пользователя — «➕ Устройство», пока есть место, и «⬅️ В меню»."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, FriendCB, Menu
from awgbot.render.devices import terms

SCREEN: Final = "devs"              # имя списка у листания и памяти страниц: одно у пользователя и гостя — чаты разные
FROM_LIST: Final = 1                # «➕ Устройство» из списка: «✖️ Отмена» ввода имени вернёт в список (4.2.x — тоже 1)


def mine_kb(items: Sequence[tuple[str, int]], page: int, *, can_add: bool) -> InlineKeyboardMarkup:
    """`items` — (подпись, номер) по порядку показа; `can_add` — есть место ещё под одно."""
    return ui.rows(
        *ui.paged(items, page, static=1, screen=SCREEN, ref=0, back=Menu(action="devices").pack(),
                  button=lambda _i, it: (it[0], DeviceCB(action="open", device_id=it[1]))),
        [(terms.ADD, DeviceCB(action="add", device_id=FROM_LIST)) if can_add else None,
         ui.to_menu(Menu(action="main"))])


def held_kb(items: Sequence[tuple[str, int]], page: int) -> InlineKeyboardMarkup:
    """Переданные гостю."""
    return ui.rows(
        *ui.paged(items, page, static=1, screen=SCREEN, ref=0, back=FriendCB(action="list").pack(),
                  button=lambda _i, it: (it[0], FriendCB(action="open", device_id=it[1]))),
        ui.to_menu(FriendCB(action="refresh")))


__all__ = ["FROM_LIST", "SCREEN", "held_kb", "mine_kb"]
