"""pairing.py — часть пакета gwjoin (см. __init__): сессия сопряжения и код.

Тело — у модуля сопряжения агента (`agent/slots/join/_pairing.py`); здесь
прежние имена методов.
"""
from __future__ import annotations

from awgbot.agent.slots.join._pairing import STALE_LINKED_S, clean_host  # noqa: F401  — прежние имена


class GwJoinPairingMixin:
    """Сессия сопряжения, код, попытки, срок, отмена."""

    # ── для слушателя ────────────────────────────────────────────────────────

    def gwjoin_addresses(self) -> list[tuple[int, str]]:
        """[(слот, адрес ВПС в /30)] живых сопряжений — слушателю канала."""
        return self.agent.join.addresses()

    def gwjoin_for_addr(self, local_ip: str, peer_ip: str) -> dict:
        """Сопряжение, чей линк принял коннект (адрес ВПС и адрес шлюза в /30)."""
        return self.agent.join.for_addr(local_ip, peer_ip)

    def gwjoin_hello(self, slot_id: int, msg: dict) -> dict:
        """hello сессии сопряжения. {"ok", "kind", "body", "why": отказ (gone |
        expired | sessions | bad), "sid", "event": для сообщения подключения
        (connected | reconnected | two), "st"}."""
        return self.agent.join.hello(slot_id, msg)

    def gwjoin_session_closed(self, slot_id: int, sid: str) -> None:
        """Сессия сопряжения закрылась: её код больше ничего не значит."""
        self.agent.join.session_closed(slot_id, sid)

    # ── отмена и срок ───────────────────────────────────────────────────────

    def gwjoin_cancel(self, slot_id: int, join_id: str = "") -> dict:
        """«⬅️ Отменить» / «↩️ Отменить замену»: запись, помеченная «closing»,
        или пусто; закрывает вызывающий (join_refused шлюзу, затем gwjoin_revert)."""
        return self.agent.join.cancel(slot_id, join_id)

    def gwjoin_revert_said(self, slot_id: int, join_id: str, err: str) -> bool:
        """Возврат, начатый слушателем или тактом, не удался: сказать человеку — один раз на запись
        (отметка и событие «возврат не удался» — телом модуля)."""
        return self.agent.join.revert_said(slot_id, join_id, err)

    def gwjoin_tick(self) -> list[dict]:
        """Такт: сопряжения, у которых вышел срок, — помечены «closing» и
        возвращены (закрывает вызывающий: join_refused, затем gwjoin_revert)."""
        return self.agent.join.tick()
