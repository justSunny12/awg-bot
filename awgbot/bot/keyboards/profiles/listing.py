"""Клавиатура списка профилей: кнопка на профиль по порядку списка, листание, «⬅️ В меню»."""
from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu


def admin_clients(rows: Sequence[tuple[int, str]], page: int = 0) -> InlineKeyboardMarkup:
    """`rows` — (номер профиля, подпись кнопки) в порядке списка; страница — по правилу десяти рядов."""
    return ui.rows(
        *ui.paged(rows, page, static=1, screen="clients", ref=0, back=Menu(action="clients").pack(),
                  button=lambda _i, r: (r[1], ClientCB(action="open", client_id=r[0]))),
        ui.to_menu(Menu(action="main")))


__all__ = ["admin_clients"]
