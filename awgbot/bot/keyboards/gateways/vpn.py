"""vpn.py — кнопки «🔀 VPN за шлюзом» в тексте экрана: режим, рецепт роутера, остальные адреса в туннеле."""
from __future__ import annotations

from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import terms
from awgbot.render.gateways import vpn as words

def mode(slot: int, on: bool) -> str:
    """Слово при режиме — вопросом о другом положении."""
    return kb.word(words.TURN_OFF if on else words.TURN_ON, kb.TRANSIT_ASK, slot, kb.OFF if on else kb.ON)


def router(slot: int) -> str:
    return kb.word(terms.SET_UP, kb.ROUTER, slot)


def tunnel(slot: int, label: str) -> str:
    return kb.word(label, kb.TUNNEL, slot)


__all__ = ["mode", "router", "tunnel"]
