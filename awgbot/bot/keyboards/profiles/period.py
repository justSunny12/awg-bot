"""Клавиатура под приглашением даты периода: тумблер «уведомить», «➡️ Не менять» (у окончания ещё «∞ Бессрочно»)
вместо прежних «-» и «0», «✖️ Отмена». Данные «Не менять» и «Бессрочно» несут шаг: кнопка приглашения к началу,
нажатая на шаге окончания (двойной тап), — устаревшая, а не «не менять» окончания."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import chat
from awgbot.render.profiles import period as words

START: Final = "start"
END: Final = "end"
KEEP: Final = "period_keep"
NEVER: Final = "period_never"


def action(what: str, step: str) -> str:
    """Действие кнопки «Не менять»/«Бессрочно» (`KEEP`/`NEVER`) на шаге `step`."""
    return f"{what}_{step}"


def period_input_kb(profile: int, *, end: bool, notify: bool = True) -> InlineKeyboardMarkup:
    step = END if end else START
    return ui.rows(
        notify_toggle(notify, ClientCB(action="ntf_period", client_id=profile)),
        [(words.KEEP, ClientCB(action=action(KEEP, step), client_id=profile)),
         (words.FOREVER, ClientCB(action=action(NEVER, step), client_id=profile)) if end else None],
        (chat.CANCEL, CancelCB(kind="edit", ref=profile)))


__all__ = ["END", "KEEP", "NEVER", "START", "action", "period_input_kb"]
