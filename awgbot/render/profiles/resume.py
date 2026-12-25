"""resume.py — слова снятия паузы профиля администратором: вопрос слоем и всплывашка итога (подпись кнопки —
`chat.RESUME_PAUSE`).

Снятие — запасной выход для человека, который запер себя паузой (Telegram у него — только через этот VPN).
Сколько дней пауза шла по факту и новый конец — ответ агента (`Resumed.days`, `Resumed.end`).
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich

ASK: Final = rich.para("▶️ <b>Снять паузу профиля?</b>",
                       "Подписка продолжится с этого момента; неиспользованные дни паузы вернутся на счёт")


def resumed_toast(clock: Clock, days: int, end: Moment | None) -> str:
    """«Пауза снята · списано 3 дн. · до 15.09.27»; пауза не шла ни дня — без «списано»."""
    spent = f" · списано {days} дн." if days else ""
    return f"Пауза снята{spent} · {'бессрочно' if end is None else f'до {clock.end_bare(end)}'}"


__all__ = ["ASK", "resumed_toast"]
