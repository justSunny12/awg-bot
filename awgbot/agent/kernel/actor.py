"""actor.py — актор текущего вызова: кто зовёт операцию модуля.

Модули агента берут актора одной функцией: вызов с провода несёт его в
диспетчере, вызов внутри процесса вне диспетчера — никого (сборка подставляет
своего актора аргументом конструктора модуля).
"""
from __future__ import annotations


def call_actor() -> str | None:
    """Актор вызова диспетчера; вне вызова — никого."""
    from awgbot.proto.dispatch import current_call      # диспетчер тянет транспорт — ядру он нужен только здесь
    try:
        return current_call().actor
    except RuntimeError:
        return None
