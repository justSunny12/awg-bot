"""days.py — слова шага «на сколько дней продлить»: выбор и ввод своего числа."""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.render.broadcast.announcement import NAMES_SHOWN, Row, names
from awgbot.render.textfmt import rich

_ASK: Final = "<b>На сколько дней продлить подписку?</b>"


def pick(step: str, unlimited: Sequence[Row]) -> tuple[str, ...]:
    """`step` — « · шаг 1 из 3»; `unlimited` — отмеченные, у кого продлевать нечего."""
    out = [rich.para(f"⏱ {_ASK}{step}"), rich.para("Продлю при отправке — всем сразу")]
    if unlimited:
        out.append(rich.para(f"∞ Не изменится: {names(unlimited, NAMES_SHOWN)}"))
    return tuple(out)


def preset(days: int) -> str:
    return f"{days} дн."


def number(step: str, hi: int) -> tuple[str, ...]:
    return rich.para(f"✏️ {_ASK}{step}"), rich.para(f"Пришли число — от 1 до {hi}")


def bad(hi: int) -> str:
    return f"Число дней — от 1 до {hi}, попробуй ещё раз"


__all__ = ["bad", "number", "pick", "preset"]
