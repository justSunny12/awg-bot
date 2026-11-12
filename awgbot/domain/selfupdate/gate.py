"""gate.py — часть пакета selfupdate (см. __init__): условие на версию другой
роли для выбора ступени и пропущенные релизы — прежние имена над модулем своей
установки агента (`agent/updates/self/_target.py`). `UpdatePeer` и `SERVER_OLD`
— те же объекты, что у модуля."""
from __future__ import annotations

from awgbot.agent.updates.self._common import SERVER_OLD, UpdatePeer

from .core import _su

__all__ = ["SERVER_OLD", "SelfUpdateGateMixin", "UpdatePeer"]


class SelfUpdateGateMixin:
    """Условие на версию другой роли и пропущенные релизы."""

    def _update_gate(self, peers=None):
        """peer(need) для выбора ступени или None — условий нет: все из peers,
        кто держит (fresh), не ниже need."""
        from awgbot.agent.updates.self._target import gate
        return gate(peers)

    def update_skipped(self) -> list:
        """[(тег, причина)] релизов новее установленного, которые не
        рассматриваются: метаданные не прочитаны. По сохранённому списку
        последней проверки, без сети."""
        return _su(self).skipped()
