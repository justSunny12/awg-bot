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
from awgbot.agent.peers.lanes import Lane, Lanes, no_iface, values
from awgbot.agent.peers.model import ADDRESS, Head, LinkLive, Live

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

    def _served(self, iface: IfName) -> Lane:
        """Полоса, на которую кладут пиры; прежний основной — не интерфейс сервера: новые записи на нём не
        рождаются, а служба хоста о нём не спрашивается."""
        lane = self._lanes.lane(iface)
        if lane.role == "old":
            raise no_iface(iface)
        return lane

    def occupied(self, iface: IfName) -> list[Addr4]:
        self._served(iface)
        out: list[Addr4] = []
        # строки — всех пиров, и с ключом не по форме: его адрес в конфиге тоже занят
        for line in self._host.allowed(iface):
            m = _FIRST_ADDR.match(line)
            if m is not None and Addr4(m.group(1)) not in out:
                out.append(Addr4(m.group(1)))
        return out

    def put(self, iface: IfName, pub: WgKey, psk: WgPriv, address: Addr4) -> bool:
        lane = self._served(iface)
        subnet = self._lanes.iface(lane).subnet
        try:
            inside = ipaddress.IPv4Address(str(address)) in ipaddress.IPv4Network(str(subnet), strict=False)
        except ValueError:
            inside = False
        if not inside:
            raise ApiError("failed", {"why": ADDRESS, "address": address})
        return self._host.peer_put(iface, Peer(pub=pub, psk=psk, ips=(Net4(f"{address}/32"),)))

    def drop(self, iface: IfName, pub: WgKey) -> bool:
        # имя не полосы службе хоста не называется: операция над ним сделала бы его интерфейсом сервера; прежний
        # основной — тоже (пира в ядре на нём уже не ищут — его гасят целиком, а после гашения правка конфига по
        # имени заново завела бы у службы хоста модель погашенного): снимать с него нечего
        if self._lanes.lane(iface).role == "old":
            return False
        return self._host.peer_del(iface, pub)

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


__all__ = ["Facts"]
