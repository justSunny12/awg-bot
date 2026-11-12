"""card.py — строка канала в карточке слота, расхождение часов.

Тело — у модуля канала агента (`agent/slots/session/_card.py`); здесь прежние
имена методов.
"""
from __future__ import annotations

from .common import chan


class CardMixin:
    # ── карточка слота ───────────────────────────────────────────────────────

    def gwlink_card(self, gw, handshake_age) -> dict:
        """Что карточка слота знает о канале: связь, код на той стороне, сверка
        конфигурации, взгляд шлюза на выход наружу — только из state."""
        return chan(self).card(gw, handshake_age)
