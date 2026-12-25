"""clear.py — ответы вопроса об очистке своих сайтов."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import RoutingCB
from awgbot.render import chat
from awgbot.render.rfaccess import clear as words


def answers(profile: int, cancel: ui.Cb) -> str:
    return ui.row((words.DO, RoutingCB(action="clear_yes", ref=profile), "danger"), (chat.NO, cancel))


__all__ = ["answers"]
