"""claim.py — claim по каналу.

Тело — у модуля канала агента (`agent/slots/session/_card.py`); здесь прежнее
имя метода.
"""
from __future__ import annotations

from .common import chan


class ClaimMixin:
    # ── claim по каналу ──────────────────────────────────────────────────────

    def gwlink_claim_in(self, slot_id: int, token: str) -> None:
        """Агент прислал токен пометки своим каналом. Разбор — gateway_claim,
        включая список нонсов."""
        chan(self).claim_in(slot_id, token)
