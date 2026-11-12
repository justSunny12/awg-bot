"""services.py — сервисы соседних сетей: приём, раздача, ответы, строка карточки.

Тело — у модуля канала агента (`agent/slots/svc/_svc.py`); здесь прежние имена
методов и ключей.
"""
from __future__ import annotations

from .common import chan


class ServicesMixin:
    # ── сервисы соседних сетей ────────────
    _GWLINK_SVC_KEY = "gwlink_svc"           # список SMB-серверов сети слота (после чистки)
    _GWLINK_PEER_SVC_KEY = "gwlink_peer_svc" # ответ слота на раздачу записей соседей

    def gwlink_services_in(self, slot_id: int, items) -> bool:
        """Список SMB-серверов сети слота от его агента. True — изменился."""
        return chan(self).services_in(slot_id, items)

    def gwlink_services(self, slot_id: int) -> list[dict]:
        return chan(self).services(slot_id)

    def _gwlink_seen_recent(self, slot_id: int, within_s: int) -> bool:
        return chan(self).seen_recent(slot_id, within_s)

    def gwlink_peer_services_for(self, gw, allowed: list[str] | None = None) -> tuple[str, list[dict]]:
        """Что раздать слоту: (отпечаток, записи); пусто — («», [])."""
        return chan(self).peer_services_for(gw, allowed)

    def gwlink_peer_services_ack_in(self, slot_id: int, body: dict) -> None:
        chan(self).peer_services_ack_in(slot_id, body)

    def gwlink_peer_services_ack(self, slot_id: int) -> dict:
        return chan(self).peer_services_ack(slot_id)

    def gwlink_services_card(self, gw) -> dict:
        """Строка карточки слота: сколько SMB у слота, сколько ему раздано и что
        с ними на шлюзе."""
        return chan(self).services_card(gw)
