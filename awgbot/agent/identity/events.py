"""events.py — что выпускает модуль identity: смену доступа администратора принятым кодом
(`claim.py`, слова — у бота). Действий «после доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({"evt_service_admin_access_changed"})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
