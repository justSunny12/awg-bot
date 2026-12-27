"""card.py — кнопки карточки шлюза: пинг — значением строки, двери в экраны шлюза словами в таблице, действия рядом.

Пинг — прежнее имя действия (`gws:ping`): его же несут кнопки сообщений до обновления. «🔄» у строки замера — сама
карточка заново.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import card as words
from awgbot.render.gateways import terms

PING: Final = "ping"


def ping(label: str, slot: int) -> str:
    return kb.word(label, PING, slot)


def recall(slot: int) -> str:
    """«отозвать» смену ключей, которая ждёт шлюз."""
    return ui.word(words.RECALL, kb.do(kb.KEYS, kb.RECALL, str(slot)))


def health(label: str, slot: int) -> str:
    return kb.word(label, kb.HEALTH, slot)


def vpn(slot: int) -> str:
    return kb.word(terms.SET_UP, kb.VPN, slot)


def router(slot: int) -> str:
    return kb.word(terms.OPEN, kb.ROUTER, slot)


def setup(slot: int) -> str:
    return kb.word(terms.OPEN, kb.SETUP, slot)


def nets(label: str, slot: int) -> str:
    return kb.word(label, kb.NETS, slot)


def refresh(slot: int) -> str:
    return kb.word(words.REFRESH, kb.CARD, slot)


def actions(slot: int, *, activate: bool, repair: bool) -> str:
    """Ряд действий: перевести трафик на шлюз в резерве; восстановить обвязку — вопрос, после него снова карточка."""
    return ui.row((words.MAKE_ACTIVE, kb.at(kb.SWITCH_ASK, slot)) if activate else None,
                  (words.REPAIR, kb.at(kb.REPAIR, slot, kb.CARD)) if repair else None)


__all__ = ["PING", "actions", "health", "nets", "ping", "recall", "refresh", "router", "setup", "vpn"]
