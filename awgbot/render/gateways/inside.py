"""inside.py — слова «🛡 SSH изнутри»: подсети, которым SSH шлюза открыт мимо фильтра, — сначала локальная сеть, затем
подсети других шлюзов."""
from __future__ import annotations

from typing import Final

TITLE: Final = "🛡 SSH изнутри"
LAN: Final = "локальная сеть"
PEER: Final = "другой шлюз"
NONE: Final = "Подсетей локальной сети и других шлюзов шлюз не прислал"
UNKNOWN: Final = "Подсети шлюза не узнать"

__all__ = ["LAN", "NONE", "PEER", "TITLE", "UNKNOWN"]
