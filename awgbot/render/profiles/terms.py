"""terms.py — слова профиля, общие экранам раздела: строки карточки (по ним подсвечивается новое значение, их называют
подсказки) и правка у них, предел мест в сводке, переспросы чисел — без знака: его ставит тот, кто показывает.

Предел 0 — «без предела»: в сводке — «∞».
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.base import _n_devices

# строки карточки
SUB: Final = "💳 Подписка"
PERIOD: Final = "Период"
SEATS: Final = "📱 Устройства"
TRAFFIC: Final = "📊 Трафик"
# правка у строки
EXTEND: Final = "продлить"
LIMIT: Final = "лимит"
CHANGE: Final = "изменить"

BAD_DEVICES: Final = "Лимит — целое число (0 — без лимита), попробуй ещё раз"
BAD_TRAFFIC: Final = "Лимит — целое число ГБ (0 — без лимита), попробуй ещё раз"


def devices(limit: int) -> str:
    """«3 устройства»; без предела — «∞ устройств»."""
    return _n_devices(limit) if limit else "∞ устройств"


__all__ = ["BAD_DEVICES", "BAD_TRAFFIC", "CHANGE", "EXTEND", "LIMIT", "PERIOD", "SEATS", "SUB", "TRAFFIC", "devices"]
