"""Фикстуры раздела «❓ Как подключить»: каталог сокета подставного агента, главная обеих ролей — заглушкой, память
номеров файлов Telegram — своя на тест."""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.handlers import home
from awgbot.bot.handlers.guide import steps
from tests5.bot import _agent
from tests5.bot.guide._stand import MAIN

sockdir = _agent.sockdir


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return MAIN, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"client": main, "invited": main})
    monkeypatch.setattr(steps, "_files", {})
