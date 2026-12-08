"""events.py — что выпускает модуль gw.sshaccess: таблица обвязки последовала за портом sshd (варианты
`followed`, `reassert_failed`; «один раз на значение» — своя отметка `gw.sshaccess.port_told`, ключ `port_seen`);
исход принятой смены порта (`done`, `failed` — такт `gw.sshaccess.change`, ровно одно на запись `port_change`).
Действий «после доставки» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_gateway_ssh_port_change, evt_gateway_ssh_port_followed

EMITS: Final = (evt_gateway_ssh_port_change, evt_gateway_ssh_port_followed)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final = frozenset({"gw.sshaccess.port_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
