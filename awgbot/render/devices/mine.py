"""mine.py — слова «📱 Мои устройства» администратора: путь со счётом мест, таблица «устройство | связь или чьё» со шлюзами
сверху, строка «лимит исчерпан», пустой список.

Двери, листание и ряд действий приходят готовыми."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render import device_label
from awgbot.render.devices import creation, terms
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

NAME: Final = "Мои устройства"           # шаг пути
SHORT: Final = "Устройства"              # он же, когда страниц несколько: с номером страницы полный в строку не встаёт
GATEWAY: Final = "шлюз"                  # справа вместо связи: её показывает карточка шлюза


def gateway(name: str, slot: int) -> str:
    """Подпись двери шлюза."""
    return f"{device_label.GATEWAY} {name or f'{GATEWAY} {slot}'}"


def page(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, add: str, *, used: int, limit: int, full: bool,
         at: tuple[int, int]) -> str:
    """Экран; в пути — занятые места: «2 из 5», без предела — «2»."""
    here = Step(NAME if at[1] < 2 else SHORT)
    return "".join([rich.path(*steps, here, tail=f"{used} из {limit}" if limit else str(used), page=page_label(*at)),
                    rich.facts(rows) or rich.para(terms.EMPTY), turns,
                    rich.para(creation.full(used, limit)) if full else "", add])


__all__ = ["GATEWAY", "NAME", "SHORT", "gateway", "page"]
