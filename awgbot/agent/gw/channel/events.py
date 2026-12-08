"""events.py — что выпускает модуль gw.channel: исход принятой передачи резервной копии серверу
(`evt_gateway_copy_relay`, `done` / `failed`). Действий «после доставки» и отметок «один раз» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_gateway_copy_relay

EMITS: Final = (evt_gateway_copy_relay,)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]
