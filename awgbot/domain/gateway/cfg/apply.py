"""apply.py — документ целиком: проверка до первого действия, разделы по порядку, ответ cfg_ack, очередь ответа.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_apply.py`); здесь
прежние имена методов и ключа.
"""
from __future__ import annotations

from awgbot.agent.gw.cfg import _apply
from awgbot.domain.gateway.agentmods import gw


class CfgApplyMixin:
    _CFG_ACK_PENDING_KEY = _apply.GWCFG_ACK_PENDING_KEY    # ответ, который не ушёл: линк перезапускался, сессия умерла

    def apply_cfg(self, msg: dict) -> dict:
        """Применить документ с сервера. Возвращает {"ack": тело cfg_ack,
        "note": текст уведомления или пусто, "ask": [разделы с новыми вопросами],
        "changed", "restart"}. Документ проверяется целиком до первого действия:
        одно значение не прошло — отвергается всё, шлюз не тронут."""
        return gw(self).cfg.apply_cfg(msg)

    # ── очередь ответа: линк перезапускался, сессия умерла ───────────────────

    def cfg_ack_pending_put(self, ack: dict) -> None:
        """В очередь, в конец: ответ на документ и ответ человека на вопрос не
        перетирают друг друга — уходят по порядку."""
        gw(self).cfg.ack_pending_put(ack)

    def cfg_ack_pending_get(self) -> dict:
        return gw(self).cfg.ack_pending_get()

    def cfg_ack_pending_clear(self) -> None:
        """Первый из очереди ушёл."""
        gw(self).cfg.ack_pending_clear()

    def cfg_answer_ack(self, answer: dict) -> dict | None:
        """Ответ серверу после решения человека: раздел — в applied или
        declined с отпечатком, поколение и отпечаток — документа, который спросил."""
        return gw(self).cfg.answer_ack(answer)
