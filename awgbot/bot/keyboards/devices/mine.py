"""Кнопки «📱 Мои устройства» администратора в тексте экрана: дверь шлюза в его карточку, листание, «➕ Устройство»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import AdminSelfCB, Menu
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.devices.terms import FROM_LIST
from awgbot.render import links
from awgbot.render.devices import terms
from awgbot.render.textfmt import rich

SCREEN: Final = "devices"            # имя списка: у кнопок листания, памяти страниц и входа в список — одно


def gateway(slot: int, label: str) -> str:
    return rich.go(links.param(links.GW, slot), label)


def turns(cur: int, total: int) -> str:
    return common.turns(SCREEN, 0, cur, total, Menu(action=SCREEN))


def add(*, first: bool) -> str:
    """«➕ Устройство»; `first` — единственное действие пустого списка."""
    cb = AdminSelfCB(action=FROM_LIST)
    return ui.row((terms.ADD, cb, "primary") if first else (terms.ADD, cb))


__all__ = ["SCREEN", "add", "gateway", "turns"]
