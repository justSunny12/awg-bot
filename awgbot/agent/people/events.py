"""events.py — что выпускает модуль people: активацию приглашения (администратору) и «место
освободилось» прежнему владельцу устройств держателя, ставшего владельцем. Действий «после доставки» и
отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_profile_guest_upgraded, evt_profile_invite_activated

EMITS: Final = (evt_profile_guest_upgraded, evt_profile_invite_activated)
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
