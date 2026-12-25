"""Кнопки «Устройства» профиля у администратора в тексте экрана: листание со своей страницей у каждого профиля и «➕
Устройство»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.profiles.terms import add_device

SCREEN: Final = "clidevs"            # имя списка у листания и памяти страниц; параметр — номер профиля


def turns(profile: int, cur: int, total: int) -> str:
    return common.turns(SCREEN, profile, cur, total, ClientCB(action="devices", client_id=profile))


def add(profile: int) -> str:
    return ui.row(add_device(profile))


__all__ = ["SCREEN", "add", "turns"]
