"""facts.py — пиры устройств на интерфейсах сервера и факты конфигов и ядра вторым потребителям.

Пиров кладёт в конфиг и в ядро служба хоста (одна правит файл и приводит к нему ядро; закрытый ключ
интерфейса за её пределы не выходит). Интерфейс здесь не формальность: во время переезда пир живёт
в конфиге своего интерфейса, и снятие с другого оставило бы его работать.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from datetime import datetime
from typing import Final

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lanes, if_addrs, values
from awgbot.agent.peers.model import (ADDRESS, NO_PEER, Head, IfaceImage, ImagePeer, LinkLive, Live, Opt)
from awgbot.agent.wire.quorum import addrs as quo_addrs
from awgbot.core.iface.model import Peer, PeerState
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4, Bytes, IfAddr4, IfName, Moment, Net4, Port, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.peers")

# первый адрес строки `AllowedIPs` как записан: приведение к сети превратило бы `10.8.1.5/24` в `10.8.1.0`,
# и занятым считался бы не тот адрес
_FIRST_ADDR: Final = re.compile(r"\s*(\d{1,3}(?:\.\d{1,3}){3})/\d+")


def _port(raw: int | None) -> Port | None:
    return Port(raw) if isinstance(raw, int) and 0 < raw <= 65535 else None


class Facts:
    def __init__(self, *, lanes: Lanes, host: Host, clock: Clock) -> None:
        self._lanes: Final = lanes
        self._host: Final = host
        self._clock: Final = clock

    def _moment(self, epoch: int | None) -> Moment | None:
        if not epoch:
            return None
        return self._clock.moment(datetime.fromtimestamp(int(epoch), STORE_TZ))

    def _live(self, p: PeerState) -> Live:
        return Live(pub=p.pub, endpoint=p.endpoint, allowed=tuple(p.allowed), handshake=self._moment(p.handshake),
                    rx=Bytes(int(p.rx)), tx=Bytes(int(p.tx)))

    # ── пиры устройств ───────────────────────────────────────────────────────

    def occupied(self, iface: IfName) -> list[Addr4]:
        self._lanes.lane(iface)
        out: list[Addr4] = []
        # строки — всех пиров, и с ключом не по форме: его адрес в конфиге тоже занят
        for line in self._host.allowed(iface):
            m = _FIRST_ADDR.match(line)
            if m is not None and Addr4(m.group(1)) not in out:
                out.append(Addr4(m.group(1)))
        return out

    def put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        lane = self._lanes.lane(iface)
        subnet = self._lanes.iface(lane).subnet
        try:
            inside = ipaddress.IPv4Address(str(address)) in ipaddress.IPv4Network(str(subnet), strict=False)
        except ValueError:
            inside = False
        if not inside:
            raise ApiError("failed", {"why": ADDRESS, "address": str(address)})
        return self._host.peer_put(iface, Peer(pub=pub, psk=psk, ips=(Net4(f"{address}/32"),)))

    def probe_put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        self._lanes.lane(iface)
        # зонду — только адрес блока зондов: адрес подсети пользователей сделал бы его устройством без записи
        if not quo_addrs.is_probe(str(address)):
            raise ApiError("failed", {"why": ADDRESS, "address": str(address)})
        return self._host.peer_put(iface, Peer(pub=pub, psk=psk, ips=(Net4(f"{address}/32"),)))

    def drop(self, iface: IfName, pub: WgKey) -> bool:
        return self._host.peer_del(iface, pub)

    # ── адреса интерфейса ────────────────────────────────────────────────────

    def addrs(self, iface: IfName) -> list[IfAddr4]:
        return list(if_addrs(self._host.addrs(iface)))

    def addr_put(self, iface: IfName, cidr: IfAddr4) -> bool:
        self._lanes.lane(iface)
        try:
            return self._host.addr_put(iface, cidr)
        finally:
            self._lanes.forget(iface)

    def addr_drop(self, iface: IfName, cidr: IfAddr4) -> bool:
        try:
            return self._host.addr_del(iface, cidr)
        finally:
            self._lanes.forget(iface)

    # ── факты конфигов и ядра ────────────────────────────────────────────────

    def heads(self) -> list[Head]:
        out: list[Head] = []
        for h in self._host.heads():
            vals = values(h.addrs)
            good = tuple(IfAddr4(v) for v in vals if SHAPES[IfAddr4](v))
            if len(good) != len(vals):
                log.warning("конфиг %s: строки Address не по форме пропущены: %s", h.name,
                            ", ".join(v for v in vals if not SHAPES[IfAddr4](v)))
            out.append(Head(name=h.name, port=_port(h.port), table_off=bool(h.table_off), joining=bool(h.joining),
                            addrs=good))
        return out

    def show(self, iface: IfName) -> list[Live]:
        return [self._live(p) for p in self._host.show(iface)]

    def live_addrs(self, iface: IfName) -> list[IfAddr4]:
        return [IfAddr4(a) for a in self._host.live_addrs(iface)]

    def link_live(self, iface: IfName) -> LinkLive:
        peers = list(self._host.show(iface))
        if not peers:
            return LinkLive(handshake=None, rx=Bytes(0), tx=Bytes(0), endpoint=None)
        p = peers[0]
        return LinkLive(handshake=self._moment(p.handshake), rx=Bytes(int(p.rx)), tx=Bytes(int(p.tx)),
                        endpoint=p.endpoint)

    def link_allowed_put(self, iface: IfName, nets: list[Net4]) -> None:
        peers = list(self._host.show(iface))
        if not peers:
            raise ApiError("failed", {"why": NO_PEER})
        # ключ стоящего пира: ключ, которого у интерфейса не было, программа завела бы новым пиром
        self._host.peer_allowed_live(iface, peers[0].pub, [str(n) for n in nets])

    def package_image(self) -> list[IfaceImage]:
        out: list[IfaceImage] = []
        for lane in self._lanes.lanes():
            img = self._host.image(lane.name)
            out.append(IfaceImage(name=img.name, addr=img.addr, port=img.port, priv=img.priv, mtu=img.mtu,
                                  opts=tuple(Opt(key=o.key, value=o.value) for o in img.opts),
                                  peers=tuple(ImagePeer(pub=p.pub, psk=p.psk, ip=p.ip) for p in img.peers)))
        return out


__all__ = ["Facts"]
