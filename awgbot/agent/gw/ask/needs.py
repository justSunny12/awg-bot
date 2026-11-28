"""needs.py — порты модуля gw.ask: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.gw.ask.model import Answered, Question, Section
from awgbot.agent.wire.gwchan.doc import Print


class Asker(Protocol):
    """Владелец вопросов своих разделов. Порт, а не событие: ответ человека должен примениться и вернуть исход в
    том же вызове."""

    def sections(self) -> tuple[Section, ...]:
        """Разделы, чьи вопросы ведёт владелец."""

    def pending(self) -> list[Question]:
        """Висящие вопросы своих разделов, уже без потерявших смысл (стоящее поменяли руками): считает на лету,
        ничего не пишет."""

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        """Применить ответ и поставить ответ серверу в очередь канала. Отпечаток не тот или вопроса нет —
        `failed{why: stale}`; потерявший смысл вопрос владелец здесь же снимает (`gw.ask.closed`). Прочие отказы — как
        у операции `answer` договора."""
