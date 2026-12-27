"""connected.py — «📶 Подключаемся»: «⬅️ Назад» к способу выдачи того же устройства, а в гайде из-под выданного кода — к
последнему шагу установки; после iPhone / iPad — «🎛 VPN в шторку»; выход."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.keyboards.guide import route
from awgbot.render.guide import connected as words


def _kb(back: GuideCB, variant: str, guest: bool) -> InlineKeyboardMarkup:
    return ui.rows(ui.back(back),
                   (words.TOGGLE, GuideCB(guide=route.TOGGLE, step=0)) if variant == route.CONNECT_APPLE else None,
                   route.home(guest))


def connected_kb(device: int, variant: str, *, guest: bool) -> InlineKeyboardMarkup:
    return _kb(GuideCB(guide=variant, step=1, dev=device), variant, guest)


def given_kb(guide: str, back: int, device: int, kind: str, *, guest: bool) -> InlineKeyboardMarkup:
    """`guide` — платформа, с которой пришли, `back` — её шаг, к которому возвращаться."""
    return _kb(GuideCB(guide=guide, step=back, dev=device, kind=kind), route.NEXT[guide], guest)


__all__ = ["connected_kb", "given_kb"]
