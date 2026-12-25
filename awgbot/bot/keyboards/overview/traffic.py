"""Кнопки «Трафика» в тексте экрана: дверь в трафик профиля и листание."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.overview import terms

SCREEN: Final = terms.TRAFFIC        # имя списка: у кнопок листания, памяти страниц и входа в список — одно
OLD: Final = "traffic_local"         # «⬅️ Назад» прежнего экрана РФ-доступа — тот же экран


def door(profile: int, label: str) -> str:
    return ui.word(label, ClientCB(action=terms.TRAFFIC_OF, client_id=profile))


def turns(cur: int, total: int) -> str:
    return common.turns(SCREEN, 0, cur, total, Menu(action=SCREEN))


__all__ = ["OLD", "SCREEN", "door", "turns"]
