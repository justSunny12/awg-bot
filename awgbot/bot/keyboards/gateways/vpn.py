"""vpn.py — кнопки «🔀 VPN за шлюзом» в тексте экрана: режим, рецепт роутера, остальные адреса в туннеле.

«включить» без подсетей ведёт не к вопросу, а в окно «сначала задай подсети» — тем же действием экрана с пометкой.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import terms
from awgbot.render.gateways import vpn as words

NO_NETS: Final = "nonets"                # `val` действия экрана: «включить», когда подсетей нет


def mode(slot: int, on: bool, nets: bool) -> str:
    """Слово при режиме: выключить, включить вопросом или — без подсетей — окном."""
    if on:
        return kb.word(words.TURN_OFF, kb.TRANSIT_ASK, slot, kb.OFF)
    if nets:
        return kb.word(words.TURN_ON, kb.TRANSIT_ASK, slot, kb.ON)
    return kb.word(words.TURN_ON, kb.VPN, slot, NO_NETS)


def router(slot: int) -> str:
    return kb.word(terms.OPEN, kb.ROUTER, slot)


def tunnel(slot: int, label: str) -> str:
    return kb.word(label, kb.TUNNEL, slot)


__all__ = ["NO_NETS", "mode", "router", "tunnel"]
