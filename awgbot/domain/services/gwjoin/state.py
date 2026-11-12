"""state.py — часть пакета gwjoin (см. __init__): запись сопряжения и память процесса.

Запись `gw_join_<слот>` ведёт хранилище модуля сопряжения агента
(`agent/slots/join/store.py`), память процесса и замок — его же
(`agent/slots/join/live.py`): здесь те же объекты под прежними именами.
"""
from __future__ import annotations

from awgbot.agent.slots.join.live import (GW_NEW_NAME, JOIN_TTL, LIVE, MAX_ATTEMPTS, MAX_SESSIONS,  # noqa: F401
                                          OPEN, OPEN_OR_CLOSING, PAIRING, _LIVE, _LOCK, live_set,
                                          new_device_name, slot_ns, slot_of)


class GwJoinStateMixin:
    _JOIN_KEY = "gw_join"               # литералом — его видит сторож реестра слотовых ключей

    def _gwjoin_key(self, slot_id: int) -> str:
        """Ключ записи сопряжения слота — тот же, что пишет хранилище модуля (слотовый ключ реестра)."""
        return self._gw_slot_key(self._JOIN_KEY, slot_id)

    def gwjoin(self, slot_id: int) -> dict:
        return self.agent.join.get(slot_id)

    def _gwjoin_save(self, slot_id: int, st: dict) -> None:
        self.agent.join.save(slot_id, st)

    def gwjoin_all(self) -> list[dict]:
        """Живые сопряжения по всем слотам, которые могут быть: строки слотов и
        номера сверх них (новый слот строки ещё не имеет)."""
        return self.agent.join.all()

    _gwjoin_live_set = staticmethod(live_set)
