"""period.py — слова правки периода профиля администратором, слоями: дата начала, дата окончания, переспросы,
всплывашка; подписи кнопок.

Даты — моменты ответов агента как записаны (`Sub.start`, конец — как его показывает карточка); показ и ввод — в поясе
часов показа. Год — только не текущий.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render import moment as _m
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich

KEEP: Final = "➡️ Не менять"
FOREVER: Final = "∞ Бессрочно"

_HINT: Final = "Пришли дату и время в формате <code>ДД.ММ.ГГГГ ЧЧ:ММ</code>; без времени — начало суток"
BAD: Final = "Не разобрал дату — формат ДД.ММ.ГГГГ ЧЧ:ММ, время можно опустить; попробуй ещё раз"
NO_START: Final = "У профиля нет даты начала — пришли её"


def start(clock: Clock, now: Moment | None) -> tuple[str, ...]:
    """«сейчас …» — в форме ввода (`Clock.fmt_input`): человек видит записанное, а не округлённое до минуты."""
    return rich.para(f"📅 <b>Начало периода</b> · сейчас {clock.fmt_input(now) or '—'}"), rich.para(_HINT)


def end(clock: Clock, now: Moment | None) -> tuple[str, ...]:
    return rich.para(f"📅 <b>Окончание периода</b> · сейчас {clock.fmt_input(now) or 'бессрочно'}"), rich.para(_HINT)


def _point(clock: Clock, at: Moment) -> str:
    """Дата периода: время — только не полночь («15.09 12:00», «15.10.27»)."""
    wall = _m.parse_iso(at, clock.tz)
    return clock.dt_bare(at) if (wall.hour or wall.minute) else clock.date(at)


def changed_toast(clock: Clock, start: Moment, end: Moment | None) -> str:
    since = f"Период: с {_point(clock, start)}"
    return f"{since}, бессрочно" if end is None else f"{since} до {_point(clock, end)}"


__all__ = ["BAD", "FOREVER", "KEEP", "NO_START", "changed_toast", "end", "start"]
