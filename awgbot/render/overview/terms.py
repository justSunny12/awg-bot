"""terms.py — слова, общие обзору и экрану профиля под ним: шаги пути, дверь в карточку профиля, «переехало или ждёт» и
счёт переезда."""
from __future__ import annotations

from typing import Final

TRAFFIC: Final = "Трафик"
MIGRATION: Final = "Переезд"
PROFILE: Final = "👤 Профиль"


def moving(name: str, *, moved: bool) -> str:
    """Подпись двери профиля или устройства: переехало целиком или ждёт."""
    return f"{'🟢' if moved else '⏳'} {name}"


def progress(done: int, total: int) -> str:
    return f"{done} из {total}"


__all__ = ["MIGRATION", "PROFILE", "TRAFFIC", "moving", "progress"]
