"""migration.py — слова обзора «Переезд»: что меняется, таблица «профиль | сколько его устройств переехало».

Параметры — только те, что меняются («было → стало»): порт, подсеть, поколение AWG; одинаковые не называем.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.lists import page_label
from awgbot.render.overview import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import plain_ip
from awgbot.render.textfmt.fit import Step

EMPTY: Final = "Переезжать некому"


def params(port: tuple[int, int] | None, subnet: tuple[str, str] | None, generation: tuple[int, int] | None) -> str:
    """«порт 43125 → 51821 · подсеть 10.8.1.0/24 → 10.9.1.0/24 · поколение AWG gen1 → gen2»; `None` — не меняется
    (или не узнать)."""
    parts = []
    if port is not None:
        parts.append(f"порт {port[0]} → {port[1]}")
    if subnet is not None:
        parts.append(f"подсеть {plain_ip(subnet[0])} → {plain_ip(subnet[1])}")
    if generation is not None:
        parts.append(f"поколение AWG gen{generation[0]} → gen{generation[1]}")
    return " · ".join(parts)


def devices(done: int, total: int) -> str:
    """«📱 1 из 3» — устройства профиля в таблице."""
    return f"📱 {terms.progress(done, total)}"


def page(steps: Sequence[Step], changes: str, rows: Iterable[tuple[str, str]], turns: str, *, at: tuple[int, int]) -> str:
    """Экран; `changes` — `params`, пусто — строки нет."""
    return "".join([rich.path(*steps, Step(terms.MIGRATION), page=page_label(*at)), rich.para(f"Меняется: {changes}") if changes else "",
                    rich.table(rows) or rich.para(EMPTY), turns])


__all__ = ["EMPTY", "devices", "page", "params"]
