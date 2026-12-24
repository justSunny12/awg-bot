"""resume.py — слова снятия паузы профиля администратором: подтверждение, всплывашка итога (подпись кнопки — у карточки
и у подтверждения одна, `chat.RESUME_PAUSE`).

Снятие — запасной выход для человека, который запер себя паузой (Telegram у него — только через этот VPN).
Сколько дней пауза шла по факту и новый конец — ответ агента (`Resumed.days`, `Resumed.end`).
"""
from __future__ import annotations


from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import confirm


def resume_ask(who: str) -> str:
    """«▶️ Снять паузу профиля [Ксюша]?» и что будет с подпиской; `who` — имя ссылкой, уже экранировано."""
    return confirm(f"▶️ Снять паузу профиля {who}?",
                   "Подписка продолжится с этого момента; неиспользованные дни паузы вернутся на счёт")


def resumed_toast(clock: Clock, name: str, days: int, end: Moment | None) -> str:
    """Всплывашка снятия, простой текст: «▶️ Ксюша: пауза снята · списано 3 дн. · подписка до 15.09.27»; пауза не
    шла ни дня — без «списано»."""
    sub = f"подписка до {clock.end(end)}" if end is not None else "подписка бессрочная"
    spent = f" · списано {days} дн." if days else ""
    return f"▶️ {name}: пауза снята{spent} · {sub}"


__all__ = ["resume_ask", "resumed_toast"]
