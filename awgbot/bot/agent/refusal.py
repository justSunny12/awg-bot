"""refusal.py — отказ агента, пришедший через клиента: какой операции он ответил.

Слова отказа для человека бот ищет по операции и причине (`bot/texts/refusals`), а в
отказе с провода операции нет — клиент помечает её сам, когда отказ проходит через него
(вызов и элемент пачки). Пометка же отличает отказ, пришедший через клиента, от
`ApiError`, который прежний слой получает, зовя модули агента напрямую: у такого слов
здесь нет, и человеку он говорит то же, что прежде.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.errors import ApiError

_OP: Final = "agent_op"


def tag(error: ApiError, op: str) -> ApiError:
    """Пометить отказ операцией `op` («модуль.операция»); помеченный не перемечается."""
    if not op_of(error):
        setattr(error, _OP, op)
    return error


def op_of(error: BaseException) -> str:
    """Операция, которой агент отказал через клиента; отказ не через клиента — пусто."""
    found = getattr(error, _OP, "")
    return found if isinstance(found, str) else ""
