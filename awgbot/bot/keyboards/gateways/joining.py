"""joining.py — кнопки сообщения подключения шлюза: ввести код и отменить, вопрос об отмене замены, «Отмена» ввода кода,
прежнее устройство после замены.

Кнопка несёт номер заявки: заявка того же слота, выпущенная позже, старую кнопку не принимает. Кнопки — в самом сообщении
(ряд богатого сообщения), а не клавиатурой: слой ввода и вопрос ложатся на то же сообщение.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot.callbacks import GwFormerCB, GwJoinCB
from awgbot.render import chat
from awgbot.render.devices import terms as device_terms
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich

CODE: Final = "code"
CANCEL: Final = "cancel"
CANCEL_YES: Final = "cancel_yes"
DROP: Final = "drop"
KEEP: Final = "keep"
BACK: Final = "cancel_no"                  # вопрос об отмене и ввод кода закрыты — сообщение с командой снова


def at(action: str, slot: int, jid: str) -> str:
    return GwJoinCB(action=action, slot=slot, jid=jid).pack()


def main(slot: int, jid: str, replace: bool) -> str:
    """Под командой: ввести код, отменить подключение (у замены — отменить замену)."""
    return rich.row(rich.button(words.CODE, at(CODE, slot, jid)),
                    rich.button(words.CANCEL_REPLACE if replace else words.CANCEL, at(CANCEL, slot, jid)))


def typing(slot: int, jid: str) -> str:
    """Под приглашением ввести код."""
    return rich.row(rich.button(chat.CANCEL, at(BACK, slot, jid)))


def asking(slot: int, jid: str) -> str:
    """Под вопросом об отмене замены: опасное слева, «Отмена» справа."""
    return rich.row(rich.button(words.CANCEL_REPLACE, at(CANCEL_YES, slot, jid), "danger"),
                    rich.button(chat.NO, at(BACK, slot, jid)))


def former(device: int, slot: int) -> str:
    """Под вопросом о прежнем устройстве: опасное слева, «Оставить» справа."""
    return rich.row(rich.button(device_terms.DELETE, GwFormerCB(action=DROP, device=device, slot=slot).pack(), "danger"),
                    rich.button(words.KEEP, GwFormerCB(action=KEEP, device=device, slot=slot).pack()))


__all__ = ["BACK", "CANCEL", "CANCEL_YES", "CODE", "DROP", "KEEP", "asking", "at", "former", "main", "typing"]
