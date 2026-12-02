"""terms.py — слова условий профиля, общие мастеру нового профиля и экрану правки: пределы мест и трафика в
сводке, переспросы имени и чисел.

Предел 0 — «без предела»: в сводке — «∞». Трафик — байты ответа агента, «в месяц».
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.base import _n_devices
from awgbot.render.units import volume

NUMBER_BAD_LIMIT: Final = "⚠️ Лимит — целое число (0 — без лимита), попробуй ещё раз"
NUMBER_BAD_TRAFFIC: Final = "⚠️ Лимит — целое число ГБ (0 — без лимита), попробуй ещё раз"
NAME_EMPTY: Final = "⚠️ Имя пустое — пришли ещё раз"


def name_long(most: int) -> str:
    """Имя длиннее, чем принимает профиль, — переспрос: обрезать молча значило бы назвать профиль не тем именем,
    которое прислали."""
    return f"⚠️ Имя длиннее {most} знаков — пришли короче"


def devices(limit: int) -> str:
    """«3 устройства»; без предела — «∞ устройств»."""
    return _n_devices(limit) if limit else "∞ устройств"


def traffic_month(limit: int) -> str:
    """«100 ГБ в месяц»; без предела — «∞ ГБ в месяц»."""
    return f"{volume(limit)} в месяц" if limit else "∞ ГБ в месяц"


__all__ = ["NAME_EMPTY", "NUMBER_BAD_LIMIT", "NUMBER_BAD_TRAFFIC", "devices", "name_long", "traffic_month"]
