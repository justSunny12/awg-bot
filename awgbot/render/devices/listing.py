"""listing.py — слова «📱 Устройства» пользователя и гостя: путь со счётом мест, таблица «устройство | связь или чьё»,
строка «лимит исчерпан», пустой список.

Двери, листание и ряд действий приходят готовыми. Имена людей экранируются здесь."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render import person
from awgbot.render.devices import creation, terms
from awgbot.render.lists import page_label
from awgbot.render.person import Person
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

NOTHING: Final = f"{terms.NOTHING_HELD} и открой ссылку из него"


def lent(holder: str) -> str:
    return f"передано: {_e(holder)}"


def of(owner: str) -> str:
    return f"от профиля {_e(owner)}"


def mine(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, *, used: int, limit: int, full: bool,
         page: tuple[int, int], add: str) -> str:
    """Свои, переданные другу и полученные от друга — одной таблицей; в пути — свои места: «2 из 3», без предела — «2»."""
    table = rich.facts(rows)
    return "".join([rich.path(*steps, tail=f"{used} из {limit}" if limit else str(used), page=page_label(*page)), table or rich.para(terms.EMPTY), turns,
                    rich.para(creation.full(used, limit)) if full else "", add])


def guest(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, *, n: int, owner: Person | None,
          page: tuple[int, int]) -> str:
    """Переданные гостю; владелец, если он один, — строкой над таблицей."""
    if not n:
        return rich.path(*steps) + rich.para(NOTHING)
    return "".join([rich.path(*steps, tail=str(n), page=page_label(*page)), rich.para(f"От профиля {person.link(owner)}") if owner is not None else "",
                    rich.facts(rows), turns])


__all__ = ["NOTHING", "guest", "lent", "mine", "of"]
