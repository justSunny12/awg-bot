"""of_profile.py — слова «Устройства» профиля у администратора (когда на карточку они не уместились): путь со счётом и
таблица. Лимит назван на карточке."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.devices import terms
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

STEP: Final = "Устройства"


def page(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, add: str, *, used: int, at: tuple[int, int]) -> str:
    return "".join([rich.path(*steps, Step(STEP), tail=str(used), page=page_label(*at)), rich.facts(rows) or rich.para(terms.EMPTY),
                    turns, add])


__all__ = ["STEP", "page"]
