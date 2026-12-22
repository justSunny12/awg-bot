"""terms.py — слова условий профиля, общие экранам раздела: предел мест в сводке и переспросы чисел (мастер нового
профиля и экран правки), подпись входа в правку условий (карточка и продление бессрочной) и в правку периода (экран
правки и подсказка продления бессрочной). Подсказка, называющая кнопку, собирается из этих подписей, а не повторяет
их буквами.

Предел 0 — «без предела»: в сводке — «∞».
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.base import _n_devices

NUMBER_BAD_LIMIT: Final = "⚠️ Лимит — целое число (0 — без лимита), попробуй ещё раз"
NUMBER_BAD_TRAFFIC: Final = "⚠️ Лимит — целое число ГБ (0 — без лимита), попробуй ещё раз"
EDIT: Final = "✏️ Изменить"
EDIT_PERIOD: Final = "✏️ Период"


def devices(limit: int) -> str:
    """«3 устройства»; без предела — «∞ устройств»."""
    return _n_devices(limit) if limit else "∞ устройств"


__all__ = ["EDIT", "EDIT_PERIOD", "NUMBER_BAD_LIMIT", "NUMBER_BAD_TRAFFIC", "devices"]
