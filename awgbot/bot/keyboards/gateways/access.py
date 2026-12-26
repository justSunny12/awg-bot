"""access.py — кнопки «🛡 SSH-доступ» шлюза в тексте экрана: «изменить» у порта, тумблер фильтра словом положения, которое он
запишет, «убрать» у адреса (номер — по полному списку, метка — от самого адреса), дверь в подсети, которым вход открыт мимо
фильтра, листание списка и «➕ Адрес» одним рядом под ним."""
from __future__ import annotations

from typing import Final

from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import access as words
from awgbot.render.gateways import terms as gw

FILTER: Final = "ssh_filter"             # фильтр снаружи; `val` — положение, которое кнопка запишет (`kb.ON`, `kb.OFF`)
DEL: Final = "ssh_del"                   # убрать адрес; `val` — `common.entry_key`


def port(slot: int) -> str:
    return kb.word(gw.EDIT, kb.IN_PORT, slot)


def switch(slot: int, on: bool) -> str:
    """Слово тумблера: `on` — в каком положении фильтр сейчас; кнопка пишет обратное."""
    return kb.word(words.TURN_OFF if on else words.TURN_ON, FILTER, slot, kb.OFF if on else kb.ON)


def remove(slot: int, n: int, entry: str) -> str:
    return kb.word(gw.REMOVE, DEL, slot, common.entry_key(n, entry))


def inside(slot: int, label: str) -> str:
    return kb.word(label, kb.SSH_INSIDE, slot)


def under(slot: int, cur: int, total: int) -> str:
    """Под списком: листание и «➕ Адрес» — одним рядом."""
    return common.turns(kb.SSH_KIND, slot, cur, total, kb.at(kb.SSH, slot), (words.ADD, kb.at(kb.IN_ADDRESS, slot)))


__all__ = ["DEL", "FILTER", "inside", "port", "remove", "switch", "under"]
