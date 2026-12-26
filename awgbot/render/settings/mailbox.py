"""mailbox.py — почтовый ящик как предмет: строка ящика, его серверы, форма адреса и вопрос «подключить почтовый ящик?»
(включают то, чему нужен ящик, а его нет). Общее «✉️ E-mail» и мастеру ящика."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

BOX: Final = "✉️ Ящик"
CONNECT: Final = "✉️ Подключить ящик"
FOR_ALERTS: Final = "Аварии на e-mail уходят только с подключённого ящика"
FOR_COPIES: Final = "Копии на e-mail уходят только с подключённого ящика"
# переспрос — простым текстом: слой отказа экранирует свои слова
NOT_MAIL: Final = "Не похоже на адрес почты — нужен вида box@example.com"


def server(host: str, port: int) -> str:
    return f"<code>{_e(host)}:{int(port)}</code>"


def ask(why: str) -> tuple[str, ...]:
    return rich.para("✉️ <b>Подключить почтовый ящик?</b>"), rich.para(why)


__all__ = ["BOX", "CONNECT", "FOR_ALERTS", "FOR_COPIES", "NOT_MAIL", "ask", "server"]
