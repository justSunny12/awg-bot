"""settings.py — слова отказов модуля настроек.

Отказы таблицы допустимого и файла настроек экраны разбирают сами (`bot/sections/conf`):
переспрос с пределами, «Не сохранено: …», общая всплывашка у кнопки. Здесь — отказ,
который прежде говорил сам бот: аварии на e-mail без подключённого ящика не включаются —
те же слова, что у вопроса раздела «🔔 Уведомления» (экран тумблера показывает вопрос с
кнопкой «✉️ Подключить ящик»; эти слова — для любого другого пути записи).
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.settings.model import NO_MAILBOX


def _no_mailbox(data: Mapping[str, object]) -> str:
    # слова — у текстов раздела: здесь та же функция, а не копия строки
    from awgbot.bot.texts.settings.backup import email_not_configured
    return email_not_configured("notify")


WORDS: Final[Mapping[tuple[str, str], Callable[[Mapping[str, object]], str]]] = {
    ("settings.set", NO_MAILBOX): _no_mailbox,
}

__all__ = ["WORDS"]
