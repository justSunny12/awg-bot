"""needs.py — порты модуля peers: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol


class Window(Protocol):
    """Порт у peers; привязка — `migration` (`migration/serves.py`). Замер живости идёт каждый такт — событием не
    снять."""

    def restart_pending(self) -> bool:
        """Переезд завершён и ждёт перезапуска процесса: прежний основной интерфейс уже погашен, и замер живости
        по нему — ложная тревога."""
