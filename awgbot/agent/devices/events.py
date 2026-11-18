"""events.py — что выпускает модуль devices (`_say.py`, слова — у бота): устройство, которое
администратор завёл профилю; снятое, переведённое и переданное кодом устройство. Действий «после
доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({"evt_device_added", "evt_device_removed", "evt_device_reassigned",
                          "evt_device_handed_over"})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
