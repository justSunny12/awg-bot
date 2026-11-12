"""drift.py — расхождение конфигурации шлюза по снимку канала: что канал сам
не закроет, одно уведомление на набор расхождений и тихий отбой.

Тело — у модуля слотов агента (`agent/slots/link/_drift.py`); здесь прежние имена.
"""

from __future__ import annotations

from typing import Optional
from awgbot.agent.slots.link._drift import DRIFT_MAX_LINES
from awgbot.domain.services.types import Notification


class DriftMixin:
    """Расхождение конфигурации шлюза по снимку канала."""
    _GW_DRIFT_NOTIFIED_KEY = "gw_drift_notified"
    _GW_DRIFT_MAX_LINES = DRIFT_MAX_LINES     # строк на группу устройств в уведомлении; дальше «…и ещё N»

    def _gw_drift_pending(self, g, items: list) -> list:
        """Что из расхождения по снимку канал сам не закроет (шлюз на связи и
        отверг текущий документ)."""
        return self.agent.link.drift_pending(g, items)

    def _gw_drift_note(self, g) -> Optional[Notification]:
        """Одно уведомление на набор расхождений, которые канал сам не закроет;
        сошлось после уведомления — один тихий отбой."""
        return self.agent.link.drift_note(g)

    def _gw_drift_text(self, g, pending: list, full: list) -> str:
        return self.agent.link.drift_text(g, pending, full)

    def gw_drift_view(self, slot_id: int) -> dict:
        """Расхождение целиком — экрану «весь список» (`list-drift-<слот>`):
        {'name', 'lines', 'n'}. Слота нет — ServiceError."""
        return self.agent.link.drift_view(slot_id)

    def _gw_admin_drift_lines(self, g, limit: int | None = None) -> list[str]:
        return self.agent.link.drift_admin_lines(g, limit)

    def gw_bundle_drift_notes(self) -> list[Notification]:
        """Уведомления о расхождении конфигурации шлюзов — только по снимку канала."""
        return self.agent.link.bundle_drift_notes()
