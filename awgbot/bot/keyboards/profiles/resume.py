"""Клавиатура снятия паузы администратором: тумблер «уведомить» и подтверждение («⬅️ Отмена» — в карточку)."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import chat
from awgbot.render.profiles import resume as words


def resume_pause_kb(profile: int, *, notify: bool) -> InlineKeyboardMarkup:
    return ui.rows(
        notify_toggle(notify, ClientCB(action="ntf_resume", client_id=profile)),
        [(chat.CONFIRM_CANCEL, ClientCB(action="open", client_id=profile)),
         (words.RESUME, ClientCB(action="resume_pause_yes", client_id=profile))])


__all__ = ["resume_pause_kb"]
