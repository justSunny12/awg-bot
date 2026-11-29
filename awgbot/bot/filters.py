"""filters.py — выбор маршрута по слову роли человека (его кладёт вход, `middleware.py`).

Только маршрутизация и рисование: можно ли исполнить действие, решает правило операции агента, а его
отказ бот переводит в слова (`errors.py`).
"""
from __future__ import annotations

from typing import Any

from aiogram.filters import BaseFilter
from aiogram.types import TelegramObject


class RoleFilter(BaseFilter):
    """Пропускает событие, если слово роли обновления — одно из названных."""

    def __init__(self, *roles: str) -> None:
        self.roles = frozenset(roles)

    async def __call__(self, event: TelegramObject, role: str = "", **kw: Any) -> bool:
        return role in self.roles


__all__ = ["RoleFilter"]
