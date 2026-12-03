"""serves.py — исполнения портов, которые модуль peers ставит нижним.

- `Peering` — порт `devices.Peering` над операциями `peers`: имена интерфейсов устройств (`lanes` из
  `iface_names` — служба хоста не спрашивается), префикс подсети выдаче адреса (`prefix` из `ifaces()`),
  общий ключ интерфейса новому пиру, занятые адреса, поставить и снять пир.
"""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.agent.devices.model import Lane
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.lanes import no_iface
from awgbot.proto.types import Addr4, IfName, WgKey, WgPriv


def _prefix(subnet: str) -> str:
    """Первые три октета подсети: «10.8.1.0/24» → «10.8.1»."""
    net = ipaddress.IPv4Network(subnet, strict=False)
    return str(net.network_address).rsplit(".", 1)[0]


class Peering:
    def __init__(self, peers: peers_api.Ifaces) -> None:
        self._peers: Final = peers

    def lanes(self) -> list[Lane]:
        return [Lane(name=n) for n in self._peers.iface_names()]

    def prefix(self, iface: IfName) -> str:
        found = next((i for i in self._peers.ifaces() if i.name == iface), None)
        if found is None:
            raise no_iface(iface)                        # окно сняли между выбором интерфейса и выдачей адреса
        return _prefix(str(found.subnet))

    def psk(self, iface: IfName) -> WgPriv:
        return self._peers.params(iface).psk

    def occupied(self, iface: IfName) -> list[Addr4]:
        return self._peers.occupied(iface)

    def put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        return self._peers.put(iface, pub, psk, address)

    def drop(self, iface: IfName, pub: WgKey) -> bool:
        return self._peers.drop(iface, pub)


__all__ = ["Peering"]
