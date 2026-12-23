"""month.py — общее слов «📊 Трафик» и трафика профиля: заголовок месяца, объём с разбивкой ↑↓ и строка трафика
через шлюзы под записью.

Разбивка — числами без единицы, в единице суммы (она стоит у суммы один раз): у суммы от терабайта и разбивка в
терабайтах, иначе «1,5 ТБ (↑1200 ↓336)» читалось бы как терабайты.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.clock import Clock
from awgbot.render.textfmt.base import month_name, sub_line
from awgbot.render.units import amount, unit_for, volume

ZERO: Final = "0 ГБ"
EMPTY: Final = "Трафика за месяц ещё нет"
RF: Final = "🇷🇺 РФ-доступ"


def title(clock: Clock) -> str:
    """«📊 Трафик за сентябрь» — месяц пояса показа; год не пишется: месяц всегда текущий."""
    return f"📊 Трафик за {month_name(clock.now.astimezone(clock.tz))}"


def flow(rx: int, tx: int) -> str:
    """«6,7 ГБ (↑5,75 ↓0,95)»."""
    total = int(rx) + int(tx)
    _unit, ub = unit_for(total)
    return f"{volume(total)} (↑{amount(rx, ub)} ↓{amount(tx, ub)})"


def total(rx: int, tx: int) -> str:
    """Итог в шапке: с разбивкой; трафика нет — «0 ГБ» без неё."""
    return flow(rx, tx) if int(rx) + int(tx) else ZERO


def rf(rx: int, tx: int, *, arrows: bool) -> str:
    """«└ 🇷🇺 РФ-доступ: 0,6 ГБ (↑0,5 ↓0,1)» под итогом; под записью списка — без разбивки."""
    return sub_line(f"{RF}: {flow(rx, tx) if arrows else volume(int(rx) + int(tx))}")


__all__ = ["EMPTY", "RF", "ZERO", "flow", "rf", "title", "total"]
