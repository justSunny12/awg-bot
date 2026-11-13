"""ask.py — очередь вопросов человеку: что висит, что открыть первым, что снято ручной правкой.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_ask.py`); здесь прежние
имена методов.
"""
from __future__ import annotations

from awgbot.domain.gateway.agentmods import gw


class CfgAskMixin:
    """Одно живое меню — один вопрос: остальные ждут в очереди (аплинк, почта,
    копия настроек шлюза — в этом порядке); решил одно — открывается
    следующее. Срока у вопроса нет."""

    def cfg_questions(self) -> list[str]:
        """Разделы с висящими вопросами по порядку очереди; вопросы, потерявшие
        смысл после ручной правки, по дороге снимаются."""
        return gw(self).cfg.questions()

    def cfg_question(self, section: str) -> dict | None:
        """Что показать: раздел и чем отличается (без значений секретов)."""
        return gw(self).cfg.question(section)

    def cfg_announce_questions(self, again: bool = False) -> list[str]:
        """Старт процесса: событие о каждом висящем вопросе, о котором очередь ещё не говорит;
        `again` — после смены бота (доставленное прежним ботом — сказать снова). Ответ — разделы."""
        return gw(self).cfg.announce(again=again)
