"""Фикстуры раздела «📱 Устройства» пользователя и гостя: каталог сокета подставного агента и главные ролей
заглушкой; `mains` — с каким входом каждая собиралась."""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.bot.handlers import home
from awgbot.bot.middleware import CLIENT, INVITED
from awgbot.render.textfmt import rich
from tests5.bot import _agent

sockdir = _agent.sockdir
MAIN = "main"                        # главная гостя — ещё прежнего вида
HOME = rich.para("main")             # пользователя — богатая, как настоящая


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> list[Who]:
    """Главные пользователя и гостя — заглушкой: их чтения раздел не проверяет, только с каким входом собраны."""
    seen: list[Who] = []

    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        seen.append(ctx["who"])
        return (MAIN if ctx["who"].profile is None else HOME), InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {CLIENT: main, INVITED: main})
    return seen
