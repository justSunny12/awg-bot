"""ops.py — исполнение договора модуля peers: служба AWG, интерфейсы сервера и пиры в них.

Тела — по частям пакета: живость (`alive`), интерфейсы и память параметров (`lanes`), пиры и факты
конфигов и ядра (`facts`), окно переезда (`window`), сверка (`sweep`). Замков модуль не заводит:
правки одного конфига упорядочивает служба хоста.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.peers.alive import Liveness
from awgbot.agent.peers.facts import Facts
from awgbot.agent.peers.lanes import Lanes
from awgbot.agent.peers.model import (Alive, Defined, Head, Iface, IfaceImage, LinkLive, Live, Params, SubnetPrefix,
                                      Swept)
from awgbot.agent.peers.sweep import Sweeper
from awgbot.agent.peers.window import Window
from awgbot.proto.types import Addr4, IfAddr4, IfName, Net4, Port, WgKey, WgPriv


class Peers:
    def __init__(self, *, liveness: Liveness, lanes: Lanes, facts: Facts, window: Window, sweeper: Sweeper) -> None:
        self._liveness: Final = liveness
        self._lanes: Final = lanes
        self._facts: Final = facts
        self._window: Final = window
        self._sweeper: Final = sweeper

    # ── служба AWG ───────────────────────────────────────────────────────────

    def alive(self) -> Alive:
        return self._liveness.alive()

    def alive_refresh(self) -> Alive:
        return self._liveness.refresh()

    def restart(self) -> None:
        self._liveness.restart()

    # ── интерфейсы сервера ───────────────────────────────────────────────────

    def ifaces(self) -> list[Iface]:
        return self._lanes.ifaces()

    def params(self, iface: IfName) -> Params:
        return self._lanes.params(iface)

    def occupied(self, iface: IfName) -> list[Addr4]:
        return self._facts.occupied(iface)

    def addrs(self, iface: IfName) -> list[IfAddr4]:
        return self._facts.addrs(iface)

    def addr_put(self, iface: IfName, cidr: IfAddr4) -> bool:
        return self._facts.addr_put(iface, cidr)

    def addr_drop(self, iface: IfName, cidr: IfAddr4) -> bool:
        return self._facts.addr_drop(iface, cidr)

    def iface_define(self, iface: IfName, subnet_prefix: SubnetPrefix, port: Port | None) -> Defined:
        return self._window.define(iface, subnet_prefix, port)

    def iface_promote(self, iface: IfName) -> None:
        self._window.promote(iface)

    def iface_retire(self, iface: IfName) -> bool:
        return self._window.retire(iface)

    def package_image(self) -> list[IfaceImage]:
        return self._facts.package_image()

    # ── пиры устройств ───────────────────────────────────────────────────────

    def put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        return self._facts.put(iface, pub, psk, address)

    def drop(self, iface: IfName, pub: WgKey) -> bool:
        return self._facts.drop(iface, pub)

    def sweep(self) -> Swept:
        return self._sweeper.sweep()

    # ── пиры-зонды кворума ───────────────────────────────────────────────────

    def probe_put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        return self._facts.probe_put(iface, pub, psk, address)

    # ── факты конфигов и ядра ────────────────────────────────────────────────

    def heads(self) -> list[Head]:
        return self._facts.heads()

    def show(self, iface: IfName) -> list[Live]:
        return self._facts.show(iface)

    def live_addrs(self, iface: IfName) -> list[IfAddr4]:
        return self._facts.live_addrs(iface)

    def link_live(self, iface: IfName) -> LinkLive:
        return self._facts.link_live(iface)

    def link_allowed_put(self, iface: IfName, nets: list[Net4]) -> None:
        self._facts.link_allowed_put(iface, nets)


__all__ = ["Peers"]
