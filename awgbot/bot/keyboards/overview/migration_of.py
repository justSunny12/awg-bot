"""Клавиатура переезда профиля: листание (страница — своя у каждого профиля) и «⬅️ Назад» в обзор переезда."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.keyboards.common import page_row
from awgbot.bot.lists.page import Page

SCREEN: Final = "migration_cl"       # имя списка; параметр — номер профиля (как у кнопок прежней версии)
ACTION: Final = "mig"                # `ClientCB.action` экрана — у кнопок листания прежней версии тот же


def migration_of_kb(profile: int, pg: Page) -> InlineKeyboardMarkup:
    return ui.rows(page_row(SCREEN, profile, pg, ClientCB(action=ACTION, client_id=profile)) or None,
                   ui.back(Menu(action="migration")))


__all__ = ["ACTION", "SCREEN", "migration_of_kb"]
