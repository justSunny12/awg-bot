"""month.py — общее слов «Трафик» и трафика профиля: месяц в пути, итог месяца и его часть через шлюзы таблицей фактов,
строки «чей | объём | через шлюзы»."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.clock import Clock
from awgbot.render.panel.client import RF_NAME
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import month_name
from awgbot.render.units import volume

TOTAL: Final = "📊 Всего"
RF: Final = f"└ 🇷🇺 {RF_NAME}"
EMPTY: Final = "Трафика за месяц ещё нет"

Row = tuple[str, str, str]              # дверь, объём, часть через шлюзы (не было — пусто)


def label(clock: Clock) -> str:
    """«сентябрь» — текущий месяц пояса показа; год не пишется: месяц всегда текущий."""
    return month_name(clock.now.astimezone(clock.tz))


def facts(used: int, rf: int) -> list[tuple[str, str]]:
    """Итог месяца; через шлюзы — когда он был."""
    return [(TOTAL, volume(used)), *([(RF, volume(rf))] if rf else [])]


def row(door: str, used: int, rf: int) -> Row:
    return door, volume(used), f"🇷🇺 {volume(rf)}" if rf else ""


def table(rows: Sequence[Row]) -> str:
    """Таблица; через шлюзы не ходил никто из показанных — без третьей колонки."""
    return rich.table(rows if any(r[2] for r in rows) else [r[:2] for r in rows])


__all__ = ["EMPTY", "RF", "Row", "TOTAL", "facts", "label", "row", "table"]
