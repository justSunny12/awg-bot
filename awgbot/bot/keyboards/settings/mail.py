"""Кнопки «✉️ E-mail»: действия раздела, ряды экрана и слоёв выбора.

«Сменить» и «Подключить ящик» ведут в мастер ящика: кнопка несёт раздел, куда мастер вернёт, — сам раздел.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.subscription.model import CODE_LEN, MAIL_POLL_S
from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.keyboards.settings import mailbox as box
from awgbot.bot.keyboards.settings import terms
from awgbot.render import chat
from awgbot.render.settings import mail as words
from awgbot.render.settings import mailbox
from awgbot.render.settings import terms as common

CHECK: Final = "check"
TEST: Final = "test"
FORGET: Final = "forget"
FORGET_YES: Final = "forget!"
SELF: Final = "resume_self"
POLLS: Final = (60, 300, 900)            # опрос ящика, секунды
CODES: Final = (6, 8, 12)                # длина кода


def do(key: str, val: str = "") -> SetCB:
    return SetCB(sec=terms.MAIL, act="do", key=key, val=val)


def change() -> str:
    return ui.word(common.CHANGE, do(box.SETUP, terms.MAIL))


def check() -> str:
    return ui.word(words.CHECK, do(CHECK))


def connect() -> str:
    return ui.row((mailbox.CONNECT, do(box.SETUP, terms.MAIL), "primary"))


def actions() -> str:
    return ui.row((words.TEST, do(TEST)), (words.FORGET, do(FORGET), "danger"))


def _no() -> tuple[str, CancelCB]:
    return chat.NO, CancelCB(kind=terms.kind(terms.MAIL))


def forget_answers() -> str:
    return ui.row((words.FORGET, do(FORGET_YES), "danger"), _no())


def self_box() -> str:
    return ui.row((words.SELF, do(SELF)))


def polls() -> str:
    """Готовые значения — одним рядом, «Отмена» — своим: в ряд вчетвером они не встают."""
    return ui.row(*((words.minutes(s), terms.choice(terms.MAIL, MAIL_POLL_S, str(s))) for s in POLLS)) + ui.row(_no())


def codes() -> str:
    return ui.row(*((str(n), terms.choice(terms.MAIL, CODE_LEN, str(n))) for n in CODES)) + ui.row(_no())


__all__ = ["CHECK", "CODES", "FORGET", "FORGET_YES", "POLLS", "SELF", "TEST", "actions", "change", "check", "codes",
           "connect", "do", "forget_answers", "polls", "self_box"]
