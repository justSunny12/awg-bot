"""progress.py — общее слов «🚚 Переезд» и переезда профиля: заголовок и счёт «N из M устройств»."""
from __future__ import annotations

from typing import Final

from awgbot.render.units import plural_ru

TITLE: Final = "🚚 Переезд"


def of(done: int, total: int) -> str:
    """«1 из 2 устройств» — склонение по второму числу («из одного устройства», «из двух устройств»)."""
    return f"{done} из {total} {plural_ru(total, 'устройства', 'устройств', 'устройств')}"


__all__ = ["TITLE", "of"]
