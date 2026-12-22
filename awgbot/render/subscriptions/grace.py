"""grace.py — слова отсрочки, взятой пользователем кнопкой уведомления."""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock

STALE: Final = "Это предложение уже неактуально"


def taken(clock: Clock, until: Moment, days: int) -> str:
    """Итог на месте уведомления: новый конец и чем за него платят."""
    return f"✅ Отсрочка взята: подписка до {clock.end(until)} — {days} дн. вычтутся из следующего продления"


def taken_toast(days: int) -> str:
    return f"Отсрочка: +{days} дн."


__all__ = ["STALE", "taken", "taken_toast"]
