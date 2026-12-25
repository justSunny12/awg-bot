"""tail.py — часть пакета textfmt (см. __init__): хвост обрезанного списка — ссылкой словами на экран со всем списком:
«… и ещё 3» (палец попадает в слово). Молча не режем."""

from __future__ import annotations

from .base import deep_link


def more_link(n: int, bot_username: str, payload: str) -> str:
    """« и ещё N» в строке-сводке — ссылкой на экран со всем списком (без имени бота — текстом)."""
    return f" {deep_link(bot_username, payload, f'и ещё {int(n)}')}" if n > 0 else ""
