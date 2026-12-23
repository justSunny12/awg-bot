"""clear.py — слова очистки своих сайтов: вопрос и итог всплывашкой."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.atoms import confirm

DO: Final = "🗑 Удалить все"
WAS_EMPTY: Final = "Список и так был пуст"


def ask(n: int) -> str:
    return confirm(f"🗑 Удалить все свои сайты ({n})?", "Общий список останется")


def cleared(n: int) -> str:
    return f"Убрано сайтов: {n}" if n else WAS_EMPTY


__all__ = ["DO", "WAS_EMPTY", "ask", "cleared"]
