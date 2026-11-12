"""decide.py — разделы с сервера, которые стоят и на шлюзе (почта, аплинк): молча или вопрос, памятка «оставить своё».

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_decide.py`); здесь
прежние имена методов, ключей и замка и прежний помощник состояния «ключ →
словарь» (им же пишет модуль: ключ — аргументом, тем же путём, что прежде).
"""
from __future__ import annotations

import json

from awgbot.agent.gw.cfg import _decide
from awgbot.agent.gw.cfg._decide import QUESTION_SECTIONS  # noqa: F401 — прежнее имя
from awgbot.domain.gateway.agentmods import gw


class CfgDecideMixin:
    """Правило «молча или вопрос» и памятка «оставить своё» — у модуля документа."""
    _CFG_KEEP_KEY = _decide.GWCFG_KEEP_KEY          # {раздел: отпечаток серверного значения, от которого отказались}
    _CFG_PENDING_KEY = _decide.GWCFG_PENDING_KEY    # {раздел: серверное значение}, пока вопрос висит
    _CFG_WAIT_KEY = _decide.GWCFG_WAIT_KEY          # {раздел: {"mine", "server", "gen", "hash"}}
    # вопрос вешает поток канала, снимает — поток экрана: один замок на модуль и прежние места
    _cfg_q_lock = _decide.Q_LOCK

    def _cfg_json(self, key: str) -> dict:
        return self.db.get_state_json(key, {}) or {}

    def _cfg_json_set(self, key: str, value: dict) -> None:
        self.db.set_state(key, json.dumps(value, ensure_ascii=False) if value else "")

    def cfg_keep(self) -> dict:
        return gw(self).cfg.keep()

    def cfg_wait(self) -> dict:
        return gw(self).cfg.wait()

    def cfg_pending(self) -> dict:
        return gw(self).cfg.pending()

    def cfg_decide(self, section: str, value: dict) -> tuple[str, str]:
        """Что делать с разделом: ("apply" | "same" | "ask" | "declined", отпечаток серверного значения)."""
        return gw(self).cfg.decide(section, value)

    def cfg_hold(self, section: str, value: dict, server_print: str, gen: int, digest: str) -> None:
        """Вопрос повис: серверное значение — в pending, отпечатки — в wait."""
        gw(self).cfg.hold(section, value, server_print, gen, digest)

    def cfg_release(self, section: str) -> None:
        """Снять вопрос: pending и wait раздела стираются."""
        gw(self).cfg.release(section)

    def cfg_question_stale(self, section: str) -> bool:
        """Стоящее поменяли руками, пока вопрос висел — вопрос снимается без памятки."""
        return gw(self).cfg.question_stale(section)

    def cfg_drop_stale_questions(self) -> list[str]:
        """Снять вопросы, потерявшие смысл; вернуть снятые разделы."""
        return gw(self).cfg.drop_stale_questions()

    # ── применение ───────────────────────────────────────────────────────────

    def cfg_apply_mail(self, mail: dict) -> dict:
        """Сохранить почту с сервера и проверить вход IMAP и SMTP."""
        return gw(self).cfg.apply_mail(mail)

    def cfg_answer(self, section: str, accept: bool) -> dict:
        """Ответ человека на вопрос. {"ok", "section", "accepted", "note", "gen", "hash", "print"};
        вопроса нет — ok False."""
        return gw(self).cfg.answer(section, accept)
