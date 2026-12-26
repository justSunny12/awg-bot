"""tunnel.py — листание «🔀 Адреса в туннеле»: страница помнится по шлюзу."""
from __future__ import annotations

from typing import Final

from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb

SCREEN: Final = kb.TUNNEL_KIND              # имя списка у листания и памяти страниц; параметр — слот


def turns(slot: int, cur: int, total: int) -> str:
    return common.turns(SCREEN, slot, cur, total, kb.at(kb.TUNNEL, slot))


__all__ = ["SCREEN", "turns"]
