"""traffic.py — слова «Трафик» за месяц: путь с месяцем, итог сервера, трафик через шлюзы вне профилей раскрываемым
блоком, таблица профилей.

«Вне профилей» — от 0,01 ГБ: меньшее — шум счётчиков (разница итога сервера и суммы устройств), его не показываем.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.clock import Clock
from awgbot.render.lists import page_label
from awgbot.render.overview import month, terms
from awgbot.render.panel.client import RF_NAME
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step
from awgbot.render.units import Split, volume

OUTSIDE_MIN: Final = 10737418                   # 0,01 ГБ в байтах
OUTSIDE: Final = f"🧐 {RF_NAME} вне профилей"
OUTSIDE_WHY: Final = "Удалённые устройства и первые минуты новых"


def entry(name: str) -> str:
    """Подпись двери профиля."""
    return f"👤 {name}"


def outside(used: int) -> str:
    """Сколько прошло через шлюзы вне профилей; внутри — что это."""
    return rich.fold(f"{OUTSIDE} · {volume(used)}", rich.para(OUTSIDE_WHY)) if used >= OUTSIDE_MIN else ""


def page(steps: Sequence[Step], clock: Clock, rows: Sequence[month.Row], turns: str, *, used: int, rf: int, beyond: int,
         at: tuple[int, int], split: Split | None = None, rf_split: Split | None = None) -> str:
    """Экран; `used`, `rf`, `beyond` — итог сервера, через шлюзы и из них вне профилей; `split`, `rf_split` — разбивка
    первых двух."""
    return "".join([rich.path(*steps, Step(terms.TRAFFIC), tail=month.label(clock), page=page_label(*at)),
                    rich.facts(month.facts(used, rf, split, rf_split)), outside(beyond), month.table(rows), turns,
                    "" if used else rich.para(month.EMPTY)])


__all__ = ["OUTSIDE", "OUTSIDE_MIN", "OUTSIDE_WHY", "entry", "outside", "page"]
