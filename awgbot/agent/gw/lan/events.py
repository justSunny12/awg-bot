"""events.py — что выпускает модуль gw.lan: своя задача списков не прошла `FAILS_TO_TELL` раз подряд (причина —
`model.RefreshWhy`, текст системы — отдельно). Действий «после доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_gateway_transit_lists_failed

EMITS: Final = (evt_gateway_transit_lists_failed,)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]
