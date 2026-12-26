"""running.py — живое сообщение хода обновления (`bot/live.py`): ключ сообщения — `fleet:<ход>`."""
from __future__ import annotations

from typing import Final

PREFIX: Final = "fleet"


def key(run: str) -> str:
    return f"{PREFIX}:{run}"


__all__ = ["PREFIX", "key"]
