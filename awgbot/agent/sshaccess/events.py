"""events.py — что выпускает модуль sshaccess: исход принятой смены порта (ровно одно на смену), таблица
последовала за sshd, sshd слушает не на порту таблицы. «Один раз на значение» — своя отметка `sshaccess.drift_told` (ключ `ssh_port_drift_seen`).
Действий «после доставки» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_firewall_ssh_port_change, evt_firewall_ssh_port_followed,
                                 evt_firewall_ssh_port_locked)

EMITS: Final = (evt_firewall_ssh_port_change, evt_firewall_ssh_port_followed, evt_firewall_ssh_port_locked)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final = frozenset({"sshaccess.drift_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
