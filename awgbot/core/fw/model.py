"""model.py — типы договора модуля fw."""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.proto.types import Addr4


@dataclass(frozen=True)
class DropImage:
    """Принятый список заблокированных адресов и его поколение (нет принятого — поколение 0, список пуст)."""
    gen: int
    addrs: tuple[Addr4, ...]
