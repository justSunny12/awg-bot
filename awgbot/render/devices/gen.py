"""gen.py — выбор устройства под выдачу у пользователя и гостя: путь с видом выдачи последним шагом и таблица «устройство |
связь или чьё». Двери — кнопки выдачи — и листание приходят готовыми."""
from __future__ import annotations

from collections.abc import Iterable, Sequence

from awgbot.render.issue import PICK
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step


def pick(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, page: tuple[int, int]) -> str:
    return "".join([rich.path(*steps, page=page_label(*page)), rich.para(PICK), rich.facts(rows), turns])


__all__ = ["pick"]
