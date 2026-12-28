"""timeutil.py — остаток срока и возраст словами из готовых секунд агента.

Моменты, пояс показа и «сейчас» — у часов экранов (`render/clock.Clock`) и общих правил момента
(`render/moment`); здесь только числа секунд: ни пояса, ни чтения часов нет.
"""
from __future__ import annotations

import math
import re
from typing import Any

from awgbot.render.units import plural_ru


def ceil_days(delta_seconds: float) -> int:
    """Секунды → целые дни, округление ВВЕРХ (ceil). 0 сек → 0 дней, 1 сек → 1."""
    return int(math.ceil(delta_seconds / 86400.0))


# ── возраст ──────────────────────────────────────────────────────────────────

def age_short(seconds: Any) -> str:
    """Возраст коротко: «40 с» / «12 мин» / «3 ч» / «12 дн 1 ч». Единицы одни
    на всех: хендшейк линка, снимок, списки, часы шлюза."""
    v = max(0, int(seconds or 0))
    if v < 90:
        return f"{v} с"
    if v < 5400:
        return f"{v // 60} мин"
    if v < 2 * 86400:
        return f"{v // 3600} ч"
    d, rest = divmod(v, 86400)
    h = rest // 3600
    return f"{d} дн {h} ч" if h else f"{d} дн"


def left_brief(seconds: int) -> str:
    """Остаток коротко по готовым секундам агента (`Sub.left_s`): «18 дн.» (дни — вверх), меньше суток — «11 ч»,
    меньше часа — «40 мин»."""
    if seconds >= 86400:
        return f"{ceil_days(seconds)} дн."
    if seconds >= 3600:
        return f"{seconds // 3600} ч"
    return f"{max(1, seconds // 60)} мин"


def fmt_remaining_short(seconds: int) -> str:
    """То же, но из готового числа секунд (для диалога сохранения остатка:
    «Сохранить неистраченный остаток (X дней Y часов)?»). Показывает дни+часы."""
    if seconds <= 0:
        return "0 минут"
    days, rem = divmod(seconds, 86400)
    hours = rem // 3600
    parts: list[str] = []
    if days:
        parts.append(f"{days} {plural_ru(days, 'день', 'дня', 'дней')}")
    if hours:
        parts.append(f"{hours} {plural_ru(hours, 'час', 'часа', 'часов')}")
    if not parts:
        minutes = max(1, seconds // 60)
        return f"{minutes} {plural_ru(minutes, 'минута', 'минуты', 'минут')}"
    return " ".join(parts)


def brief_units(text: str) -> str:
    """«5 дней 3 часа 10 минут» → «5 дн 3 ч 10 мин» — для шапки панели;
    единицы те же, что у age_short."""
    text = re.sub(r"\b(дней|дня|день)\b", "дн", text)
    text = re.sub(r"\b(часов|часа|час)\b", "ч", text)
    return re.sub(r"\b(минут|минуты|минута)\b", "мин", text)


__all__ = ["age_short", "brief_units", "ceil_days", "fmt_remaining_short", "left_brief"]
