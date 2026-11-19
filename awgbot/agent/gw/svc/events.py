"""events.py — модуль gw.svc событий не выпускает: проверки группы `svc` видны в мониторе, уведомлений не дают."""
from __future__ import annotations

from typing import Final

EMITS: Final[tuple[str, ...]] = ()
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]
