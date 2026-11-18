"""events.py — что выпускает модуль access: событий нет, сигнал один — интерфейсам о том, что
ответ `whoami` устарел (`ops.Access.changed`)."""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({"sig_access_changed"})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset[str]()

__all__ = ["ACKS", "EMITS", "ONCE"]
