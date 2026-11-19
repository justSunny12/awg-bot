"""events.py — модуль gw.own событий не выпускает: состояние своих списков видно в мониторе (проверка группы
`own`), уведомлений о нём нет."""
from __future__ import annotations

from typing import Final

EMITS: Final[tuple[str, ...]] = ()
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]
