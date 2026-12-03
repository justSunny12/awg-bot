"""resume.py — слова снятия паузы профиля администратором: подтверждение, след итога, подпись кнопки (она же —
вход с карточки).

Снятие — запасной выход для человека, который запер себя паузой (Telegram у него — только через этот VPN).
Сколько дней пауза шла по факту и новый конец — ответ агента (`Resumed.days`, `Resumed.end`).
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import confirm

RESUME: Final = "▶️ Снять паузу"


def resume_ask(who: str) -> str:
    """«▶️ Снять паузу профиля [Ксюша]?» и что будет с подпиской; `who` — имя ссылкой, уже экранировано."""
    return confirm(f"▶️ Снять паузу профиля {who}?",
                   "Подписка продолжится с этого момента; неиспользованные дни паузы вернутся на счёт")


def resumed_note(clock: Clock, who: str, days: int, end: Moment | None) -> str:
    """След снятия одной строкой: «▶️ [Ксюша]: пауза снята · списано 3 дн. · подписка до 15.09.27»; пауза не
    шла ни дня — без «списано»."""
    sub = f"подписка до {clock.end(end)}" if end is not None else "подписка бессрочная"
    spent = f" · списано {days} дн." if days else ""
    return f"▶️ {who}: пауза снята{spent} · {sub}"


__all__ = ["RESUME", "resume_ask", "resumed_note"]
