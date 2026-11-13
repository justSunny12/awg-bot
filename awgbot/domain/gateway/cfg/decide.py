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
