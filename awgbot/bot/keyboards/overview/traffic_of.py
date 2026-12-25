"""Листание трафика профиля: страница — своя у каждого профиля."""
from __future__ import annotations

from typing import Final

from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.overview import terms

SCREEN: Final = "traffic_dev"        # имя списка; параметр — номер профиля
ACTION: Final = terms.TRAFFIC_OF   # `ClientCB.action` экрана


def turns(profile: int, cur: int, total: int) -> str:
    return common.turns(SCREEN, profile, cur, total, ClientCB(action=ACTION, client_id=profile))


__all__ = ["ACTION", "SCREEN", "turns"]
