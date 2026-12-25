"""migration_of.py — слова переезда профиля: путь со счётом его устройств, дверь в карточку профиля, таблица «устройство |
когда выходило на связь»."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.lists import page_label
from awgbot.render.overview import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

EMPTY: Final = "Устройств нет"


def page(steps: Sequence[Step], who: str, rows: Iterable[tuple[str, str]], turns: str, *, done: int, total: int,
         at: tuple[int, int]) -> str:
    """Экран; `who` — дверь в карточку профиля."""
    return "".join([rich.path(*steps, tail=terms.progress(done, total), page=page_label(*at)), rich.facts([(terms.PROFILE, who)]),
                    rich.table(rows) or rich.para(EMPTY), turns])


__all__ = ["EMPTY", "page"]
