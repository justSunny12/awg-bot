"""events.py — что выпускает модуль firewall: «вход снаружи открыт всем» — раз на состав имён
(`firewall.open_told`, ключ `ssh_open_unresolved_seen`). Действий «после доставки» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_firewall_ssh_open_to_all

EMITS: Final = (evt_firewall_ssh_open_to_all,)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final = frozenset({"firewall.open_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
