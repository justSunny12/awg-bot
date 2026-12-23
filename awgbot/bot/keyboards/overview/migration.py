"""Клавиатура обзора «🚚 Переезд»: листание и «⬅️ В меню»."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import Menu
from awgbot.bot.keyboards.common import page_row
from awgbot.bot.lists.page import Page

SCREEN: Final = "migration"          # имя списка у листания и памяти страниц — как у кнопок прежней версии


def migration_kb(pg: Page) -> InlineKeyboardMarkup:
    return ui.rows(page_row(SCREEN, 0, pg, Menu(action=SCREEN)) or None, ui.to_menu(Menu(action="main")))


__all__ = ["SCREEN", "migration_kb"]
