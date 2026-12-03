"""Клавиатура «🟡 Истекают»: «⏱ Имя» по две в ряд — продлить прямо из списка, листание, «⬅️ В меню».

Кнопки страницы — те же профили, что строки этой страницы (срез `Page.start:Page.stop`): страница текста режется
не длиннее `PER_PAGE` строк, чтобы кнопки с листанием и «В меню» уложились в десять рядов."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.keyboards.common import page_row
from awgbot.bot.lists.page import Page
from awgbot.render.profiles import expiring as words

SCREEN: Final = "expiring"            # имя списка у `paging` и кнопок листания
PER_PAGE: Final = 16                  # восемь рядов по две кнопки


def expiring_kb(rows: Sequence[tuple[int, str]], pg: Page) -> InlineKeyboardMarkup:
    """`rows` — (номер профиля, имя) всего списка по порядку; кнопки — только страницы `pg`."""
    buttons = [(words.button(name), ClientCB(action="extend_exp", client_id=n)) for n, name in rows[pg.start:pg.stop]]
    return ui.rows(*ui.grid(buttons, 2), page_row(SCREEN, 0, pg, Menu(action=SCREEN)) or None,
                   ui.to_menu(Menu(action="main")))


__all__ = ["PER_PAGE", "SCREEN", "expiring_kb"]
