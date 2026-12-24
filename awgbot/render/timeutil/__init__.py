"""
timeutil/ — остаток срока и возраст словами из готовых секунд агента.

Моменты, пояс показа и «сейчас» — у часов экранов (`render/clock.Clock`) и общих правил момента
(`render/moment`); здесь только числа секунд: ни пояса, ни чтения часов в пакете нет.
"""
from __future__ import annotations

from .fmt import _plural_ru, age_ago, age_short, brief_units, ceil_days, fmt_remaining_short, left_brief

__all__ = ["_plural_ru", "age_ago", "age_short", "brief_units", "ceil_days", "fmt_remaining_short", "left_brief"]
