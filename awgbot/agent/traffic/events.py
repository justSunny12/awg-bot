"""events.py — что выпускает модуль traffic: исчерпание и порог предела, добавку, месячный сброс, правку
предела профиля. Действий «после доставки» и отметок «уже сказано» каталога нет: сказанное за месяц —
отметки строки квоты."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_traffic_bonus_granted, evt_traffic_limit_changed, evt_traffic_month_reset,
                                 evt_traffic_quota_exceeded, evt_traffic_quota_warning)

EMITS: Final = (evt_traffic_bonus_granted, evt_traffic_limit_changed, evt_traffic_month_reset,
                evt_traffic_quota_exceeded, evt_traffic_quota_warning)
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
