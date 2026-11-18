"""serves.py — исполнения портов, которые модуль peers ставит нижним и своим местам портов.

- `Peering` — порт `devices.Peering` над операциями `peers`: интерфейсы устройств (`lanes` из
  `ifaces()`), общий ключ интерфейса новому пиру, занятые адреса, поставить и снять пир.
- `Leading` — исполнение своего порта `Following` «не следует» для роли без резерва (гостевой
  экземпляр): устройства решает этот процесс.
"""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.agent.devices.model import Lane
from awgbot.agent.peers import api as peers_api
from awgbot.proto.types import Addr4, IfName, WgKey, WgPriv


def _prefix(subnet: str) -> str:
    """Первые три октета подсети: «10.8.1.0/24» → «10.8.1»."""
    net = ipaddress.IPv4Network(subnet, strict=False)
    return str(net.network_address).rsplit(".", 1)[0]


class Peering:
    def __init__(self, peers: peers_api.Ifaces) -> None:
        self._peers: Final = peers

    def lanes(self) -> list[Lane]:
        return [Lane(name=i.name, prefix=_prefix(str(i.subnet))) for i in self._peers.ifaces()]

    def psk(self, iface: IfName) -> WgPriv:
        return self._peers.params(iface).psk

    def occupied(self, iface: IfName) -> list[Addr4]:
        return self._peers.occupied(iface)

    def put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        return self._peers.put(iface, pub, psk, address)

    def drop(self, iface: IfName, pub: WgKey) -> bool:
        return self._peers.drop(iface, pub)


class Leading:
    def following(self) -> bool:
        return False


__all__ = ["Leading", "Peering"]
