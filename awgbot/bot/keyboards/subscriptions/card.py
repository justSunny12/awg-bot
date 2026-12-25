"""Слово-кнопка экрана «💳 Подписка» пользователя — у строки приостановки."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import PauseCB
from awgbot.render.subscriptions import card as words


def act(profile: int, *, can_pause: bool, can_resume: bool) -> str:
    """Снять свою паузу или взять, пока её можно поставить; ни то ни другое — пусто."""
    if can_resume:
        return ui.word(words.LIFT, PauseCB(action="resume", ref=profile))
    return ui.word(words.TAKE, PauseCB(action="ask", ref=profile)) if can_pause else ""


__all__ = ["act"]
