"""Фикстуры раздела «РФ-доступ»: каталог сокета подставного агента и главные трёх ролей заглушкой."""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.handlers import home
from tests5.bot import _agent

sockdir = _agent.sockdir
MAIN = "main"


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главные — заглушкой: их чтения раздел не проверяет."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return MAIN, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main, "client": main, "invited": main})
