"""Клавиатуры продления: тумблеры остатка (только при остатке) и «уведомить» выше сроков (сроки срабатывают сразу),
сроки — общим рядом раздела, «⬅️ Отмена» — туда, откуда пришли (карточка или «Истекают»); бессрочной — только путь
в «✏️ Изменить».

«∞» у продления нет: бессрочной продление не делают."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, PeriodCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.bot.keyboards.profiles import kinds as kinds_kb
from awgbot.render import chat
from awgbot.render.profiles import card as card_words
from awgbot.render.profiles import extend as words

EXTEND: Final = "extend"              # контекст кнопок срока продления (`PeriodCB.ctx`)


def extend_kb(ref: int, kinds: Sequence[tuple[str, str]], *, keep: bool, has_remainder: bool, back: ui.Cb,
              notify: bool) -> InlineKeyboardMarkup:
    return ui.rows(
        ((words.KEEP_ON if keep else words.KEEP_OFF), PeriodCB(kind="keep_tgl", ctx=EXTEND, ref=ref, keep=int(not keep)))
        if has_remainder else None,
        notify_toggle(notify, ClientCB(action="ntf_extend", client_id=ref)),
        *kinds_kb.terms(kinds, EXTEND, ref, keep=keep),
        (chat.CONFIRM_CANCEL, back))


def extend_forever_kb(profile: int) -> InlineKeyboardMarkup:
    """Продление бессрочной: срок задаётся в «✏️ Изменить» — туда и назад."""
    return ui.rows([(card_words.EDIT, ClientCB(action="edit", client_id=profile)),
                    ui.back(ClientCB(action="open", client_id=profile))])


__all__ = ["EXTEND", "extend_forever_kb", "extend_kb"]
