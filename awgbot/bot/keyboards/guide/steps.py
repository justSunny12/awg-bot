"""steps.py — кнопки шага установки и шторки: «⬅️ Назад» и «Далее ➡️» (на последнем шаге установки —
«📶 Подключение»), затем выход в меню роли."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.keyboards.guide import route
from awgbot.render.guide import steps as words


def step_kb(guide: str, step: int, *, guest: bool) -> InlineKeyboardMarkup:
    last = words.count(guide) - 1
    forward: list[ui.Button]
    if route.INSTALLED.get(guide) == step:
        forward = [(words.INSTALLED, GuideCB(guide=route.NEXT[guide], step=0)),
                   (words.NO_PLAY, GuideCB(guide=guide, step=step + 1))]
    elif step < last:
        forward = [(words.NEXT, GuideCB(guide=guide, step=step + 1))]
    elif guide in route.NEXT:
        forward = [(words.CONNECT, GuideCB(guide=route.NEXT[guide], step=0))]
    else:
        forward = []
    return ui.rows([ui.back(GuideCB(guide=guide, step=step - 1)) if step > 0 else None, *forward],
                   route.to_menu(guest))


__all__ = ["step_kb"]
