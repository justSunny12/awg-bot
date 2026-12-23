"""sites.py — клавиатура «📋 Свои сайты»: «➖» на адрес (номер — по полному списку, метка — от самого адреса: номер
один сменит хозяина, стоит списку сдвинуться), добавить, очистить, назад — в панель с неприменёнными отметками."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.keyboards.common import entry_tag
from awgbot.render.rfaccess.terms import ADD_SITE, CLEAR

SCREEN = "rtsites"


def sites_kb(profile: int, domains: list[str], page: int) -> InlineKeyboardMarkup:
    def entry(i: int, dom: str) -> ui.Button:
        return (f"➖ {dom}", RoutingCB(action="del", ref=profile, idx=i, tag=entry_tag(dom)))
    return ui.rows(
        *ui.paged(domains, page, static=2, screen=SCREEN, ref=profile,
                  back=RoutingCB(action="sites", ref=profile).pack(), button=entry),
        [(ADD_SITE, RoutingCB(action="add", ref=profile)),
         (CLEAR, RoutingCB(action="clear", ref=profile)) if domains else None],
        ui.back(RoutingCB(action="panel", ref=profile, tag="back")))


__all__ = ["SCREEN", "sites_kb"]
