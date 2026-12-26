"""monitor.py — слова «🩺 Мониторинг»: как часто смотреть и когда сообщать."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.rich import NEST
from awgbot.render.units import plural_ru

POLL: Final = "⏱ Опрос"
STREAK: Final = "🔢 Алерт после"
OUTAGE: Final = "⏳ Простой AWG"
LOUD: Final = f"{NEST}со звуком"
LOUD_SAID: Final = "Простой со звуком"

POLL_ASK: Final = "Частота опроса"
STREAK_ASK: Final = "Замеров до алерта"
OUTAGE_ASK: Final = "Порог простоя"
MINUTES: Final = " мин"

NOTE: Final = ("Алерт приходит, когда заданное количество замеров подряд хуже порога, — одиночный скачок не считается.\n"
               "О простое AWG сообщу, когда он дольше порога. Со звуком — круглые сутки, без звука — по правилам тихих часов")


def streak(n: int) -> str:
    return f"{n} {plural_ru(n, 'плохого замера', 'плохих замеров', 'плохих замеров')}"


def outage(minutes: int) -> str:
    return f"дольше {minutes} мин"


__all__ = ["LOUD", "LOUD_SAID", "MINUTES", "NOTE", "OUTAGE", "OUTAGE_ASK", "POLL", "POLL_ASK", "STREAK", "STREAK_ASK", "outage",
           "streak"]
