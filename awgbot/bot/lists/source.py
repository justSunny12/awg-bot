"""source.py — откуда снимок: шаги пути к экрану-источнику и раздел панели — по данным `back`, записанным вместе со
снимком (в том числе прежней версией).

Шаг встаёт только для экрана, который бот разбирает сейчас: данные, которых больше никто не берёт, привели бы к
«кнопка устарела» — такой снимок остаётся без шага. Экран шлюза — только администратору и без имени шлюза: с ним путь
не встаёт в строку, а чей это список, говорит заголовок; шлюз уже сняли — экран откроет список шлюзов и скажет об этом.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, TypeVar

from aiogram.filters.callback_data import CallbackData

from awgbot.bot.callbacks import GwSlotCB, RoutingCB
from awgbot.bot.keyboards.bar import Section
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.middleware import ADMIN
from awgbot.render.gateways import terms as gw_words
from awgbot.render.lists import CARD_STEP, bare
from awgbot.render.rfaccess.terms import SITES
from awgbot.render.textfmt.fit import Step

C = TypeVar("C", bound=CallbackData)

SITES_ACTION: Final = "sites"
# экраны шлюза, с которых пишут снимок: действие кнопки → шаг
_GW: Final = {gw.CARD: CARD_STEP, gw.SETUP: gw_words.SETUP_STEP, gw.HEALTH: bare(gw_words.HEALTH), gw.SSH: bare(gw_words.SSH),
              gw.VPN: bare(gw_words.VPN), gw.ROUTER: bare(gw_words.ROUTER), gw.NETS: bare(gw_words.NETS)}


@dataclass(frozen=True)
class Source:
    """Шаги пути между корнем раздела и снимком и раздел, отмеченный в панели."""
    steps: tuple[Step, ...] = ()
    section: Section = "home"


def _unpack(cls: type[C], data: str) -> C | None:
    try:
        return cls.unpack(data)
    except (ValueError, TypeError):                       # чужой префикс, другое число полей, поле не того вида
        return None


def of(back: str, role: str, own: int | None) -> Source:
    """Источник снимка для смотрящего `role`; `own` — профиль смотрящего: свои сайты чужого профиля администратор
    открывает из «Профилей»."""
    sites = _unpack(RoutingCB, back) if back else None
    if sites is not None and sites.action == SITES_ACTION:
        foreign = role == ADMIN and own is not None and int(sites.ref) != int(own)
        return Source((Step(bare(SITES), sites.pack()),), "profiles" if foreign else "home")
    at = _unpack(GwSlotCB, back) if back and role == ADMIN else None
    if at is None or at.action not in _GW:
        return Source()
    return Source((Step(_GW[at.action], at.pack()),), "gateways")


__all__ = ["SITES_ACTION", "Source", "of"]
