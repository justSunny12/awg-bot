"""events.py — слова «👥 События профилей»: о чём из жизни профилей сообщать администратору."""
from __future__ import annotations

from typing import Final

ACTIVATION: Final = "Активация"
GRACE: Final = "Отсрочка"
OVER: Final = "Лимит исчерпан"
BONUS: Final = "Бонусный объём"
LEAD: Final = "О чём из жизни профилей сообщать"
NOTE: Final = ("Активация — по приглашению открыли профиль.\n"
               "Отсрочка — профиль взял её после конца подписки.\n"
               "Лимит исчерпан и бонусный объём — профиль упёрся в месячный лимит трафика и получил добавку")

__all__ = ["ACTIVATION", "BONUS", "GRACE", "LEAD", "NOTE", "OVER"]
