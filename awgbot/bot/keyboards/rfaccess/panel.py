"""panel.py — кнопки экрана «🇷🇺 РФ-доступ» в его тексте: глагол у устройства и ряд «на всех» — в данных то, чего хотят, а не
«переключить»: повтор касания безвреден; слово у своих сайтов, листание."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.rfaccess.terms import FROM_PANEL
from awgbot.render import toggle
from awgbot.render.rfaccess import panel as words

SCREEN: Final = "rtpanel"               # имя списка у листания


def switch(device: int, on: bool) -> str:
    """Глагол у устройства; `on` — как сейчас."""
    return ui.word(toggle.TURN_OFF if on else toggle.TURN_ON, RoutingCB(action="off" if on else "on", ref=device))


def every(profile: int, *, can_on: bool, can_off: bool) -> str:
    return ui.row((words.ALL_ON, RoutingCB(action="all_on", ref=profile)) if can_on else None,
                  (words.ALL_OFF, RoutingCB(action="all_off", ref=profile)) if can_off else None)


def sites(profile: int, *, some: bool) -> str:
    """Своих сайтов нет — сразу ввод, есть — список."""
    if some:
        return ui.word(words.SITES_OPEN, RoutingCB(action="sites", ref=profile))
    return ui.word(words.SITES_ADD, RoutingCB(action="add", ref=profile, tag=FROM_PANEL))


def turns(profile: int, cur: int, total: int) -> str:
    return common.turns(SCREEN, profile, cur, total, RoutingCB(action="panel", ref=profile))


__all__ = ["SCREEN", "every", "sites", "switch", "turns"]
