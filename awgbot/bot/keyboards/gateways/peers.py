"""Кнопки «🔗 Связь подсетей»: имя шлюза — дверь в карточку, листание."""
from __future__ import annotations

from typing import Final

from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb

SCREEN: Final = kb.PEERS_KIND               # имя списка у листания и памяти страниц — вид реестра


def card(slot: int, label: str) -> str:
    """`label` — простой текст."""
    return kb.word(label, kb.CARD, slot)


def turns(cur: int, total: int) -> str:
    return common.turns(SCREEN, 0, cur, total, kb.at(kb.PEERS, 0))


__all__ = ["SCREEN", "card", "turns"]
