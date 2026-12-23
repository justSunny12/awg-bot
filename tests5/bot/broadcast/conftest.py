"""Фикстуры раздела «Объявление»: каталог сокета подставного агента и главная администратора заглушкой."""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.broadcast import send
from awgbot.bot.middleware import ADMIN
from tests5.bot import _agent
from tests5.bot.broadcast._stand import MAIN

sockdir = _agent.sockdir


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главная администратора — заглушкой: её чтения раздел не проверяет."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return MAIN, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {ADMIN: main})


@pytest.fixture(autouse=True)
def calm(monkeypatch) -> None:
    """Замок «та же выборка только что» — свой на каждый тест."""
    monkeypatch.setattr(send, "_last", {})
