"""Ряд вопроса «Подключить почтовый ящик?»."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render import chat
from awgbot.render.settings import mailbox as words


def answers(sec: str) -> str:
    """`sec` — раздел, где спросили: «Отмена» оставляет его без слоя, а мастер ящика возвращает туда же."""
    return ui.row((words.CONNECT, SetCB(sec=terms.MAIL, act="do", key="setup", val=sec)), (chat.NO, CancelCB(kind=terms.kind(sec))))


__all__ = ["answers"]
