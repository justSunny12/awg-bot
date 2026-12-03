"""terms.py — слова условий профиля, общие экранам раздела: пределы мест и трафика в сводке и переспросы имени
и чисел (мастер нового профиля и экран правки), остаток подписки коротко (карточка и продление), подпись входа в
правку условий (карточка и продление бессрочной) и в правку периода (экран правки и подсказка продления
бессрочной), подпись снятия паузы (карточка и подтверждение снятия). Подсказка, называющая кнопку, собирается из
этих подписей, а не повторяет их буквами.

Предел 0 — «без предела»: в сводке — «∞». Трафик — байты ответа агента, «в месяц».
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.base import _n_devices
from awgbot.render.timeutil import ceil_days
from awgbot.render.units import volume

NUMBER_BAD_LIMIT: Final = "⚠️ Лимит — целое число (0 — без лимита), попробуй ещё раз"
NUMBER_BAD_TRAFFIC: Final = "⚠️ Лимит — целое число ГБ (0 — без лимита), попробуй ещё раз"
NAME_EMPTY: Final = "⚠️ Имя пустое — пришли ещё раз"
EDIT: Final = "✏️ Изменить"
EDIT_PERIOD: Final = "✏️ Период"
RESUME: Final = "▶️ Снять паузу"


def name_long(most: int) -> str:
    """Имя длиннее, чем принимает профиль, — переспрос: обрезать молча значило бы назвать профиль не тем именем,
    которое прислали."""
    return f"⚠️ Имя длиннее {most} знаков — пришли короче"


def left_brief(seconds: int) -> str:
    """Остаток коротко по секундам агента (`Sub.left_s`): «18 дн.» (дни — вверх), меньше суток — «11 ч», меньше
    часа — «40 мин»."""
    if seconds >= 86400:
        return f"{ceil_days(seconds)} дн."
    if seconds >= 3600:
        return f"{seconds // 3600} ч"
    return f"{max(1, seconds // 60)} мин"


def devices(limit: int) -> str:
    """«3 устройства»; без предела — «∞ устройств»."""
    return _n_devices(limit) if limit else "∞ устройств"


def traffic_month(limit: int) -> str:
    """«100 ГБ в месяц»; без предела — «∞ ГБ в месяц»."""
    return f"{volume(limit)} в месяц" if limit else "∞ ГБ в месяц"


__all__ = ["EDIT", "EDIT_PERIOD", "NAME_EMPTY", "NUMBER_BAD_LIMIT", "NUMBER_BAD_TRAFFIC", "RESUME", "devices",
           "left_brief", "name_long", "traffic_month"]
