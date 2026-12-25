"""traffic_of.py — слова трафика профиля за месяц: путь с именем и месяцем, дверь в карточку профиля и его итог,
таблица устройств со значком состояния."""
from __future__ import annotations

from collections.abc import Sequence

from awgbot.render.clock import Clock
from awgbot.render.lists import page_label
from awgbot.render.overview import month, terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step


def entry(icon: str, name: str) -> str:
    """Подпись двери устройства."""
    return f"{icon} {name}"


def page(steps: Sequence[Step], clock: Clock, who: str, rows: Sequence[month.Row], turns: str, *, used: int, rf: int,
         at: tuple[int, int]) -> str:
    """Экран; `who` — дверь в карточку профиля."""
    return "".join([rich.path(*steps, tail=month.label(clock), page=page_label(*at)),
                    rich.facts([(terms.PROFILE, who), *month.facts(used, rf)]), month.table(rows), turns,
                    "" if used else rich.para(month.EMPTY)])


__all__ = ["entry", "page"]
