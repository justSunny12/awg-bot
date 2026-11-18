"""events.py — что выпускает модуль users: правку числа мест владельцу (`_say.py`, слова — у бота).
Действий «после доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({"evt_profile_terms_changed"})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
