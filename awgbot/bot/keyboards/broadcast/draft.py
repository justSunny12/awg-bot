"""draft.py — кнопки черновика: «изменить» у ответа, «📢 Отправить» под проверкой, «Отмена» — к отметкам, черновик цел."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.keyboards.broadcast.terms import HERE
from awgbot.render import chat
from awgbot.render.broadcast import draft as words


def change(action: str) -> str:
    """`action` — шаг, к которому вернуться: `targets`, `days`, `text`."""
    return ui.word(words.CHANGE, BroadcastCB(action=action))


def cancel() -> str:
    """Под приглашением к вводу."""
    return ui.row((chat.CANCEL, HERE))


def close() -> str:
    """Под отказом, после которого вводить нечего: экран отметок без него."""
    return ui.row((chat.CLOSE, HERE))


def send() -> str:
    return ui.row((words.SEND, BroadcastCB(action="send"), "primary"), (chat.NO, HERE))


__all__ = ["cancel", "change", "close", "send"]
