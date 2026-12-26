"""events.py — слова «👥 События профилей»: о чём из жизни профилей сообщать администратору."""
from __future__ import annotations

from typing import Final

ACTIVATION: Final = "Активация"
GRACE: Final = "Отсрочка"
OVER: Final = "Лимит исчерпан"
BONUS: Final = "Бонусный объём"
LEAD: Final = "О чём из жизни профилей сообщать"

__all__ = ["ACTIVATION", "BONUS", "GRACE", "LEAD", "OVER"]
