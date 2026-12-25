"""sites.py — кнопки «📋 Свои сайты» в тексте экрана: «убрать» у адреса (номер — по полному списку, метка — от самого адреса:
номер один сменит хозяина, стоит списку сдвинуться), добавить, очистить, листание."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.rfaccess.terms import SITES_SCREEN
from awgbot.render.rfaccess import sites as words
from awgbot.render.rfaccess.terms import ADD_SITE, CLEAR


def remove(profile: int, i: int, domain: str) -> str:
    return ui.word(words.REMOVE, RoutingCB(action="del", ref=profile, idx=i, tag=common.entry_tag(domain)))


def actions(profile: int, *, some: bool) -> str:
    add = RoutingCB(action="add", ref=profile)
    if not some:
        return ui.row((ADD_SITE, add, "primary"))
    return ui.row((ADD_SITE, add), (CLEAR, RoutingCB(action="clear", ref=profile), "danger"))


def turns(profile: int, cur: int, total: int) -> str:
    return common.turns(SITES_SCREEN, profile, cur, total, RoutingCB(action="sites", ref=profile))


__all__ = ["actions", "remove", "turns"]
