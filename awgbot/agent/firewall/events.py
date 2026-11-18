"""events.py — что выпускает модуль firewall: начало пробы входа и её итог (тем же шагом, что открывает и
закрывает её запись; ключ обновляемого сообщения — `trial:{trial}`), «вход снаружи открыт всем» — раз на
состав имён (`firewall.open_told`, ключ `ssh_open_unresolved_seen`). Действий «после доставки» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_firewall_applied_unconfirmed, evt_firewall_change_confirmed,
                                 evt_firewall_rolled_back, evt_firewall_ssh_open_to_all)

EMITS: Final = (evt_firewall_applied_unconfirmed, evt_firewall_change_confirmed, evt_firewall_rolled_back,
                evt_firewall_ssh_open_to_all)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final = frozenset({"firewall.open_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
