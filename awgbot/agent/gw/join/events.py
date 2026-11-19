"""events.py — модуль gw.join событий не выпускает: человек у терминала шлюза читает ход сопряжения (`progress`),
ход в чате бота сервера — события области «слоты»."""
from __future__ import annotations

from typing import Final

EMITS: Final[tuple[str, ...]] = ()
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]
