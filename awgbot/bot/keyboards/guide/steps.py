"""steps.py — кнопки шага установки и шторки: «⬅️ Назад» и «Далее ➡️» (на последнем шаге установки —
«📶 Подключение»), затем выход в меню роли. Устройство, у которого открыт гайд, едет во всех кнопках (`route`)."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.keyboards.guide import route
from awgbot.render.guide import steps as words


def step_kb(guide: str, step: int, *, guest: bool, device: int = 0, kind: str = "") -> InlineKeyboardMarkup:
    def at(n: int) -> GuideCB:
        return GuideCB(guide=guide, step=n, dev=device, kind=kind)

    last = words.count(guide) - 1
    forward: list[ui.Button]
    if route.INSTALLED.get(guide) == step:
        forward = [(words.INSTALLED, route.after(guide, device, kind)), (words.NO_PLAY, at(step + 1))]
    elif step < last:
        forward = [(words.NEXT, at(step + 1))]
    elif guide in route.NEXT:
        forward = [(words.CONNECT, route.after(guide, device, kind))]
    else:
        forward = []
    return ui.rows([ui.back(at(step - 1)) if step > 0 else None, *forward],
                   route.home(guest))


__all__ = ["step_kb"]
