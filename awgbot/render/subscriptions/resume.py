"""resume.py — слова снятия своей паузы пользователем: итог первой строкой экрана подписки и отказ снять чужую."""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock

BY_ADMIN: Final = "Эту паузу поставил администратор — снять её может только он"


def resumed_note(clock: Clock, days: int, end: Moment | None) -> str:
    """«✅ Пауза снята · прошло 3 дн. · подписка до 15.09.27 12:00 (UTC+5)»."""
    until = f"подписка до {clock.dt(end)}" if end is not None else "подписка бессрочная"
    return f"✅ Пауза снята · прошло {days} дн. · {until}"


__all__ = ["BY_ADMIN", "resumed_note"]
