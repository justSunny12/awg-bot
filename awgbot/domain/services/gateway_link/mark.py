"""mark.py — пометка устройства шлюзом по claim канала, снятие слота, подпись
сообщений, локальные подсети слота, политика слотов.

Тело — у модуля слотов агента (`agent/slots/mark/`); здесь прежние имена.
"""

from __future__ import annotations

from typing import Optional
from awgbot.agent.slots.mark._lan import LAN_SUBNETS_MAX, PRIVATE_NETS
from awgbot.agent.slots.mark._remove import REMOVED_KEEP_DAYS, REMOVED_MAX


class MarkMixin:
    """Пометка устройства шлюзом по claim канала (gwchannel/claim), снятие слота,
    подпись сообщений, локальные подсети слота, политика слотов."""
    # ── пометка устройства по claim канала ───────────────────────────────────
    _GW_NONCES_KEY = "gw_claim_nonces"

    def gateway_claim(self, token: str) -> dict:
        """Токен `claim`, присланный агентом по каналу: {'status': 'marked'|'already',
        'device', 'gateway'}. Слот занят другим устройством — ServiceError."""
        return self.agent.mark.claim(token)

    def gateway_candidates(self) -> list:
        """Устройства админа, выпущенные ботом и не занятые слотами."""
        return self.agent.mark.candidates()

    def _slot_forget(self, slot_id: int) -> None:
        """Всё состояние слота — в БД и в памяти (ключи «со слотом» по реестру slotkeys)."""
        self.agent.mark.slot_forget(slot_id)

    _REMOVED_KEY = "gw_removed"
    _REMOVED_KEEP_DAYS = REMOVED_KEEP_DAYS
    _REMOVED_MAX = REMOVED_MAX

    def gateway_set_preferred(self, slot_id: Optional[int]) -> None:
        self.agent.mark.set_preferred(slot_id)

    _LAN_SUBNETS_MAX = LAN_SUBNETS_MAX          # подсетей на слот — как _MAX_SUBNETS документа на шлюзе
    _PRIVATE_NETS = PRIVATE_NETS

    def _ensure_gateway_policy(self) -> None:
        self.agent.mark.ensure_policy()
