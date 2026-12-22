"""Фикстуры раздела «💳 Подписка»: каталог сокета подставного агента и главная пользователя заглушкой."""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.handlers import home
from tests5.bot import _agent
from tests5.bot.subscriptions._stand import MAIN

sockdir = _agent.sockdir


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главная пользователя — заглушкой: её чтения раздел не проверяет."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return MAIN, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"client": main})
