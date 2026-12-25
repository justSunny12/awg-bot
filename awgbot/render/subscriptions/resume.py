"""resume.py — слова снятия своей паузы пользователем: всплывашка и отказ снять чужую."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.atoms import Toast

BY_ADMIN: Final = "Эту паузу поставил администратор — снять её может только он"


def resumed(days: int) -> str:
    """Всплывашкой: «Пауза снята · прошло 3 дн.»."""
    return f"{Toast.pause_lifted} · прошло {days} дн."


__all__ = ["BY_ADMIN", "resumed"]
