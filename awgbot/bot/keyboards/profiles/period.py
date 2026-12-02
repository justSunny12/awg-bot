"""Клавиатура под приглашением даты периода: тумблер «уведомить», «➡️ Не менять» (у окончания ещё «∞ Бессрочно»)
вместо прежних «-» и «0», «✖️ Отмена»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import chat
from awgbot.render.profiles import period as words


def period_input_kb(profile: int, *, end: bool, notify: bool = True) -> InlineKeyboardMarkup:
    return ui.rows(
        notify_toggle(notify, ClientCB(action="ntf_period", client_id=profile)),
        [(words.KEEP, ClientCB(action="period_keep", client_id=profile)),
         (words.FOREVER, ClientCB(action="period_never", client_id=profile)) if end else None],
        (chat.CANCEL, CancelCB(kind="edit", ref=profile)))


__all__ = ["period_input_kb"]
