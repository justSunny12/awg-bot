"""Клавиатура «📦 Без профиля»: кнопка на устройство по порядку списка, листание, «⬅️ В меню»."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, Menu

SCREEN: Final = "unassigned"         # имя списка: у кнопок листания, памяти страниц и входа в список — одно


def unassigned(rows: Sequence[tuple[int, str]], page: int) -> InlineKeyboardMarkup:
    """`rows` — (номер устройства, подпись кнопки) в порядке списка."""
    return ui.rows(
        *ui.paged(rows, page, static=1, screen=SCREEN, ref=0, back=Menu(action=SCREEN).pack(),
                  button=lambda _i, r: (r[1], DeviceCB(action="open", device_id=r[0]))),
        ui.to_menu(Menu(action="main")))


__all__ = ["SCREEN", "unassigned"]
