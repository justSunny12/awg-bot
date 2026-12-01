"""lists.py — слова экранов-списков и экрана «весь список»: метка страницы, «сейчас» живого вида, снимки
событий («от …», «больше нет», «больше не хранится», хвост снимка).

Бот разбивает список на страницы и хранит снимки сам; здесь только то, что человек видит о странице и о
снимке. Числа хранилища (сколько снимков держит чат, сколько дней живёт снимок) приходят аргументами:
констант бота `render` не знает.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock

# шапка живого вида, открытого из уведомления или следа: данные на момент открытия, а не события
NOW: Final = "сейчас"
SNAP_GONE: Final = "📋 Этого списка больше нет"
# хвост снимка после «… и ещё N — »: отрезанное хранилищем — в журнале; чего источник не дал — нигде
_TAIL_IN_LOG: Final = "полный список в журнале бота"
_TAIL_LEFT_OUT: Final = "в снимок не вошли"


def page_label(cur: int, total: int) -> str:
    """«стр. 2 из 3» в шапке — только когда страниц больше одной; cur — с нуля."""
    return f"стр. {cur + 1} из {total}" if total > 1 else ""


def when(clock: Clock, at: Moment) -> str:
    """Момент снимка часами показа («27.10 14:05 (UTC+3)»); нечитаемый — пусто."""
    try:
        return clock.dt(at)
    except (ValueError, TypeError):
        return ""


def snap_at(clock: Clock, at: Moment) -> str:
    """«от 27.10 14:05 (UTC+3)» — последним в шапке снимка: данные на момент события."""
    shown = when(clock, at)
    return f"от {shown}" if shown else ""


def snap_stale(at: str, why: str, per_chat: int, days: int) -> str:
    """Снимка больше нет: вытеснен новыми (`evicted` — чат держит не больше per_chat снимков) или протух (срок
    days дней). at — момент снимка словами показа (`when`), пусто — без него."""
    head = f"📋 Список от {at} больше не хранится" if at else "📋 Этот список больше не хранится"
    if why == "evicted":
        return f"{head} — бот держит {per_chat} последних списков чата"
    return f"{head} — списки событий бот хранит {days} дней"


def snap_tail(left: int, missing: int, cut_here: bool, note: str = "") -> str:
    """Последняя строка снимка, когда вошли не все: «… и ещё N — …». missing — сколько элементов источник не
    передал строками (в журнале их нет); cut_here — хранилище обрезало и само (отрезанное — в журнале); note —
    чем кончить строку, когда остаток лежит не в журнале этого бота."""
    if note:
        tail = note
    elif missing and cut_here:
        tail = f"{missing} {_TAIL_LEFT_OUT}, остальные — в журнале бота"
    else:
        tail = _TAIL_LEFT_OUT if missing else _TAIL_IN_LOG
    return f"… и ещё {left} — {tail}"


__all__ = ["NOW", "SNAP_GONE", "page_label", "snap_at", "snap_stale", "snap_tail", "when"]
