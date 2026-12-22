"""Клавиатура экрана «💳 Подписка» пользователя."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import Menu, PauseCB
from awgbot.render import chat
from awgbot.render.subscriptions import terms


def card_kb(profile: int, *, can_pause: bool, can_resume: bool) -> InlineKeyboardMarkup:
    """Пауза, пока её можно поставить, или снятие своей; «⬅️ В меню» — всегда."""
    act: ui.Button | None = None
    if can_resume:
        act = (chat.RESUME_PAUSE, PauseCB(action="resume", ref=profile))
    elif can_pause:
        act = (terms.PAUSE, PauseCB(action="ask", ref=profile))
    return ui.rows([act, ui.to_menu(Menu(action="main"))])


__all__ = ["card_kb"]
