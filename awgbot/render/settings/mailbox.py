"""mailbox.py — вопрос «подключить почтовый ящик?»: включают то, чему нужен ящик, а его нет."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich

CONNECT: Final = "✉️ Подключить ящик"
FOR_ALERTS: Final = "Аварии на e-mail уходят только с подключённого ящика"
FOR_COPIES: Final = "Копии на e-mail уходят только с подключённого ящика"


def ask(why: str) -> tuple[str, ...]:
    return rich.para("✉️ <b>Подключить почтовый ящик?</b>"), rich.para(why)


__all__ = ["CONNECT", "FOR_ALERTS", "FOR_COPIES", "ask"]
