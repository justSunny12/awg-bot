"""Клавиатура «📱 Мои устройства» администратора: устройства (шлюзы вверху), листание, «➕ Устройство», пока есть
место, и «⬅️ В меню»."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import AdminSelfCB, Menu
from awgbot.bot.keyboards import device_row
from awgbot.render.devices import terms

SCREEN: Final = "devices"            # имя списка: у кнопок листания, памяти страниц и входа в список — одно


def mine_admin(rows: Sequence[device_row.Row], page: int, *, can_add: bool) -> InlineKeyboardMarkup:
    """`can_add` — у профиля есть место ещё под одно устройство."""
    return ui.rows(
        *ui.paged(device_row.ordered(rows), page, static=1, screen=SCREEN, ref=0, back=Menu(action=SCREEN).pack(),
                  button=lambda _i, r: device_row.button(r)),
        [(terms.ADD, AdminSelfCB(action="add")) if can_add else None, ui.to_menu(Menu(action="main"))])


__all__ = ["SCREEN", "mine_admin"]
