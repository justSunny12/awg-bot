"""events.py — что выпускает модуль subscription: истечение и скорый конец срока, продление, правку
дат, отсрочку, приостановку и её снятие. Действий «после доставки» и отметок «уже сказано» каталога нет:
сказанные пороги — колонка строки срока."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_subscription_expired, evt_subscription_expires_soon, evt_subscription_extended,
                                 evt_subscription_grace_taken, evt_subscription_paused,
                                 evt_subscription_period_changed, evt_subscription_resumed)

EMITS: Final = (evt_subscription_expired, evt_subscription_expires_soon, evt_subscription_extended,
                evt_subscription_grace_taken, evt_subscription_paused, evt_subscription_period_changed,
                evt_subscription_resumed)
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
