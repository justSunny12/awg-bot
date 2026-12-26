"""Кнопки «🛰 Расхождения конфигурации» шлюза: листание; страница помнится по слоту."""
from __future__ import annotations

from typing import Final

from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb

SCREEN: Final = kb.DRIFT_KIND               # имя списка у листания и памяти страниц — вид реестра


def turns(slot: int, cur: int, total: int) -> str:
    return common.turns(SCREEN, slot, cur, total, kb.at(kb.DRIFT, slot))


__all__ = ["SCREEN", "turns"]
