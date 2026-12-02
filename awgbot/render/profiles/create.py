"""create.py — слова мастера нового профиля: имя → устройства → трафик → срок.

Строки — из простых значений: имя, предел мест (0 — без предела), предел трафика в ГБ (0 — без предела). Подписи
сроков и отказ «вида нет» — `kinds`, переспросы имени и чисел — `terms`: они общие с продлением и правкой.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.profiles import terms
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e

NEW_NAME: Final = head("➕ Новый профиль") + " — как назвать?"
# кнопка срока из мастера, данных которого уже нет (бот перезапускался, кнопка старого мастера)
STALE_DIALOG: Final = "Диалог устарел — открой создание профиля заново"


def new_devs(name: str) -> str:
    return head(f"➕ {_e(name)}") + " — сколько устройств?"


def new_devs_other(name: str) -> str:
    """«✏️ Другое» на шаге устройств."""
    return head(f"✏️ {_e(name)}") + " — сколько устройств?\n\nПришли число; 0 — без лимита"


def new_traffic(name: str, devs: int) -> str:
    return (head(f"➕ {_e(name)}", meta=[terms.devices(devs)])
            + " — сколько трафика в месяц?\nЛимит общий на все устройства")


def new_traffic_other(name: str, devs: int) -> str:
    """«✏️ Другое» на шаге трафика."""
    return (head(f"✏️ {_e(name)}", meta=[terms.devices(devs)])
            + " — сколько трафика в месяц?\n\nПришли число ГБ; 0 — без лимита")


def new_period(name: str, devs: int, gb_limit: int) -> str:
    t = f"{gb_limit} ГБ" if gb_limit else "∞ ГБ"
    return head(f"➕ {_e(name)}", meta=[terms.devices(devs), t]) + " — срок подписки?"


__all__ = ["NEW_NAME", "STALE_DIALOG", "new_devs", "new_devs_other", "new_period", "new_traffic", "new_traffic_other"]
