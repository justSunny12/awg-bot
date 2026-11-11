"""_streak.py — гистерезис тревог по сериям замеров.

Тревога — после N плохих замеров подряд, отбой — после N хороших. Счётчики с
потолком N: выше него они ничего не решают, а без потолка каждый спокойный
замер был бы записью на диск. Замер без данных серий не двигает: «не смог
посмотреть» — не норма и не отказ.

«Взведено» правило не переключает: слово отдаётся, пока его не назовут
доставленным, — сеть падает вместе с бедой, и тревога, записанная до
отправки, не ушла бы, а первым и единственным словом пришёл бы отбой.

Одно правило на всех: по нему считают тревоги ресурсов хоста этого модуля и
серии прежнего слоя (монитор шлюза).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Word = Literal["high", "recovered"]


@dataclass(frozen=True)
class Counts:
    """Серии замеров подряд: превышений и нормы."""
    hi: int = 0
    lo: int = 0


def advance(was: Counts, bad: bool | None, armed: bool, streak: int) -> tuple[Counts, Word | None]:
    """Следующие серии и слово, которое пора сказать: `high` — серия превышений
    дошла до порога, а тревога не взведена; `recovered` — серия нормы дошла до
    порога при взведённой тревоге. `bad is None` — замера нет: всё как было."""
    if bad is None:
        return was, None
    if bad:
        now = Counts(hi=min(was.hi + 1, streak), lo=0)
        return now, ("high" if now.hi >= streak and not armed else None)
    now = Counts(hi=0, lo=min(was.lo + 1, streak))
    return now, ("recovered" if now.lo >= streak and armed else None)
