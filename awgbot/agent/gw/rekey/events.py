"""events.py — что выпускает модуль gw.rekey: итоги смены ключей линка — новые ключи не поднялись, линк на новых
ключах. Смена с `auto` (довоз I1, ключи после кода сопряжения) итогов человеку не говорит — только строки журнала;
приём, замена, отзыв и срок приглашения — тоже строки журнала (об отзыве и сроке говорит сервер). Действий «после
доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_gateway_link_keys_failed, evt_gateway_link_keys_switched

FAILED: Final = evt_gateway_link_keys_failed
SWITCHED: Final = evt_gateway_link_keys_switched

EMITS: Final = (FAILED, SWITCHED)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "FAILED", "ONCE", "SWITCHED"]
