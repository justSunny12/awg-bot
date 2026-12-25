"""Ряд вопроса «Удалить профиль?»."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.profiles.terms import cancel
from awgbot.render.profiles import delete as words


def answers(profile: int) -> str:
    return ui.row((words.DELETE_DO, ClientCB(action="delete_yes", client_id=profile), "danger"), cancel(profile))


__all__ = ["answers"]
