"""period.py — слова правки периода профиля администратором: приглашения к дате начала и окончания, переспрос,
итог; подписи кнопок под приглашением.

Даты — моменты ответов агента как записаны (`Sub.start`, конец как его показывает карточка); показ и ввод — в
поясе часов показа, приглашение называет его метку. Год — только не текущий.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render import moment as _m
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e

KEEP: Final = "➡️ Не менять"
FOREVER: Final = "∞ Бессрочно"

PERIOD_BAD: Final = ("⚠️ Не разобрал дату — формат <code>ДД.ММ.ГГГГ ЧЧ:ММ</code>, время можно опустить; "
                     "попробуй ещё раз")
PERIOD_NO_START: Final = "⚠️ У профиля нет даты начала — пришли её"


def _hint(clock: Clock) -> str:
    """Ввод — стенные часы пояса показа: приглашение называет его метку."""
    return (f"Пришли дату и время по {clock.label()} в формате <code>ДД.ММ.ГГГГ ЧЧ:ММ</code>; "
            "без времени — начало суток")


def _now_at(clock: Clock, at: Moment) -> str:
    """«сейчас …» приглашения — в форме ввода (`Clock.fmt_input`): значение копируется и правится, а не набирается
    заново; секунды — только ненулевые, как прежде: человек видит записанное значение, а не округлённое до минуты."""
    return clock.fmt_input(at)


def start_prompt(clock: Clock, name: str, start: Moment | None) -> str:
    cur = _now_at(clock, start) if start is not None else "—"
    return head(f"📅 Начало периода профиля {_e(name)}", meta=[f"сейчас {cur}"]) + f"\n\n{_hint(clock)}"


def end_prompt(clock: Clock, name: str, end: Moment | None) -> str:
    cur = _now_at(clock, end) if end is not None else "бессрочно"
    return head(f"📅 Окончание периода профиля {_e(name)}", meta=[f"сейчас {cur}"]) + f"\n\n{_hint(clock)}"


def _point(clock: Clock, at: Moment) -> str:
    """Дата периода: время с меткой пояса — только не полночь («15.09 12:00 (UTC+5)», «15.10.27»)."""
    wall = _m.parse_iso(at, clock.tz)
    return clock.dt(at) if (wall.hour or wall.minute) else clock.date(at)


def changed_note(clock: Clock, start: Moment, end: Moment | None) -> str:
    if end is None:
        return f"✅ Период: с {_point(clock, start)}, бессрочно"
    return f"✅ Период: с {_point(clock, start)} до {_point(clock, end)}"


__all__ = ["FOREVER", "KEEP", "PERIOD_BAD", "PERIOD_NO_START", "changed_note", "end_prompt", "start_prompt"]
