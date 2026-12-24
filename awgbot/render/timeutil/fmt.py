"""fmt.py — часть пакета timeutil (см. __init__): возраст и остаток срока из готовых секунд, склонения."""

from __future__ import annotations

import math
import re
from typing import Any

from awgbot.render.units import plural_ru as _plural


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


def age_ago(seconds: Any) -> str:
    """«40 с назад» / «12 мин назад» / «3 ч назад» / «2 дн назад» — age_short
    с «назад»; меньше секунды — «только что», None — пусто (возраст
    неизвестен)."""
    if seconds is None:
        return ""
    v = int(seconds)
    if v < 1:
        return "только что"
    return age_short(v) + " назад"


def _plural_ru(n: int, forms: tuple[str, str, str]) -> str:
    """Русские склонения: forms=(1, 2-4, 5+). Напр. ('день','дня','дней')."""
    return _plural(n, forms[0], forms[1], forms[2])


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
        parts.append(f"{days} {_plural_ru(days, ('день', 'дня', 'дней'))}")
    if hours:
        parts.append(f"{hours} {_plural_ru(hours, ('час', 'часа', 'часов'))}")
    if not parts:
        minutes = max(1, seconds // 60)
        return f"{minutes} {_plural_ru(minutes, ('минута', 'минуты', 'минут'))}"
    return " ".join(parts)


def brief_units(text: str) -> str:
    """«5 дней 3 часа 10 минут» → «5 дн 3 ч 10 мин» — для шапки панели;
    единицы те же, что у age_short."""
    text = re.sub(r"\b(дней|дня|день)\b", "дн", text)
    text = re.sub(r"\b(часов|часа|час)\b", "ч", text)
    return re.sub(r"\b(минут|минуты|минута)\b", "мин", text)
