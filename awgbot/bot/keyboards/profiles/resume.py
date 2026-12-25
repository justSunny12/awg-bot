"""Ряды вопроса «Снять паузу профиля?»: тумблер «уведомить», снятие и «Отмена»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.bot.keyboards.profiles.terms import cancel
from awgbot.render import chat

TOGGLE: Final = "ntf_resume"


def rows(profile: int, *, notify: bool) -> str:
    return (ui.row(notify_toggle(notify, ClientCB(action=TOGGLE, client_id=profile)))
            + ui.row((chat.RESUME_PAUSE, ClientCB(action="resume_pause_yes", client_id=profile)), cancel(profile)))


__all__ = ["TOGGLE", "rows"]
