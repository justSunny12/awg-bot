"""events.py — что выпускает модуль blocks: ручную блокировку и её снятие (`_say.py`, слова — у бота).
Действий «после доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({"evt_profile_blocked", "evt_profile_unblocked"})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
