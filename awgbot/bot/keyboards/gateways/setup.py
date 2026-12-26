"""setup.py — кнопки «⚙️ Настройки шлюза»: глаголы строк, ряд «заменить · снять», ответы вопроса «снять?».

Имена действий вопроса — прежние (`remove_ask`, `remove_yes`): кнопка «да» сообщения до обновления без открытого вопроса
устарела, а не снимает шлюз.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import setup as words
from awgbot.render.gateways import terms

REMOVE_ASK: Final = "remove_ask"
REMOVE_YES: Final = "remove_yes"


def edit(field: str, slot: int) -> str:
    """«изменить» у строки поля ввода `field`."""
    return kb.word(terms.EDIT, field, slot)


def ssh(slot: int) -> str:
    return kb.word(terms.SET_UP, kb.SSH, slot)


def actions(slot: int) -> str:
    return ui.row((words.REPLACE, kb.at(kb.JOIN, slot)), (words.REMOVE, kb.at(REMOVE_ASK, slot), "danger"))


def answers(slot: int) -> str:
    """Опасное — слева, «Отмена» возвращает настройки шлюза."""
    return ui.row((words.REMOVE, kb.at(REMOVE_YES, slot), "danger"), (chat.NO, CancelCB(kind=kb.SETUP_KIND, ref=slot)))


__all__ = ["REMOVE_ASK", "REMOVE_YES", "actions", "answers", "edit", "ssh"]
