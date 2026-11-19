"""links.py — стороны постоянных линков шлюзов основы в зоне (сторона резерва).

По слову `slots` основы (открытый ключ шлюзовой стороны и общий ключ на слот) резерв заводит сторону зоны: свои
ключи, порт, /30 из `reserve.rsv_cidrs` (зона — первый адрес, шлюз — второй), параметры протокола; конфиг — службе
хоста (`zone.link_put`, её поднимает оболочка зоны), параметры — в `rsv_guest_links`, ответ — тело `slots_ok`.
Порты сторон — во вход хоста (UDP-сокет у хоста), разделом файервола.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import secrets
from dataclasses import replace
from typing import Callable, Final, Sequence

from awgbot.agent.firewall.api import FactsUnknown
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.zone.api import ZoneHost
from awgbot.agent.reserve.zone.model import PORT_HI, PORT_LO, PORT_TRIES, ZoneRefused
from awgbot.agent.reserve.zone.needs import Configs, Listening, PeerSt
from awgbot.agent.reserve.zone.record import RecordBroken, Side, Store
from awgbot.agent.wire.pair.words import AwgParam, ZoneAsk, ZoneSide
from awgbot.core.link.model import Conf, ConfLine
from awgbot.proto.types import IfName, Port, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.reserve")

_KEY: Final = re.compile(r"[A-Za-z0-9+/]{43}=")          # ключ AWG: base64 от 32 байт
SLOT_MAX: Final = 253
OBF_KEYS: Final = ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4")

Keypair = Callable[[], tuple[WgPriv, WgKey]]
RandBelow = Callable[[int], int]


class NoFreePort(RuntimeError):
    """Свободный порт для стороны зоны не нашёлся за `PORT_TRIES` попыток: слово `slots` не принято целиком."""


def iface(slot: int) -> IfName:
    """Имя стороны линка слота в зоне — то же, что у линка слота на основе."""
    return IfName("awglink" if int(slot) == 1 else f"awglink{int(slot)}")


def obfuscation(rand: RandBelow = secrets.randbelow) -> tuple[tuple[str, str], ...]:
    """Jc…H4 — как у скриптов поставки: S1 + 56 ≠ S2, диапазоны H без пересечений."""
    def rnd(lo: int, hi: int) -> int:
        return lo + rand(hi - lo + 1)

    def h_range(lo: int, hi: int) -> str:
        start = rnd(lo, hi - 200000)
        return f"{start}-{start + rnd(50000, 150000)}"

    s1, s2 = rnd(15, 150), rnd(15, 150)
    while s1 + 56 == s2:
        s2 = rnd(15, 150)
    values = (str(rnd(3, 10)), str(rnd(8, 15)), str(rnd(40, 70)), str(s1), str(s2), str(rnd(15, 150)),
              str(rnd(15, 150)), h_range(5, 500000000), h_range(500000001, 1000000000),
              h_range(1000000001, 1500000000), h_range(1500000001, 2000000000))
    return tuple(zip(OBF_KEYS, values))


def cidr_for(cidrs: Sequence[object], slot: int) -> str:
    """/30 стороны слота: строка `reserve.rsv_cidrs` по номеру слота, за краем перечня — следом за первой."""
    i = int(slot) - 1
    if 0 <= i < len(cidrs):
        return str(cidrs[i])
    base = ipaddress.ip_network(str(cidrs[0]) if cidrs else "10.99.97.0/30", strict=False)
    return str(ipaddress.ip_network((int(base.network_address) + 4 * i, 30)))


def conf_of(side: Side, keepalive: str) -> Conf:
    """Конфиг стороны: единственный пир — шлюз; туда уходит и РФ-трафик пользователей основы наружу (таблица
    РФ-доступа зоны ведёт в этот линк), обратно — ответы."""
    zone_addr = str(next(iter(ipaddress.ip_network(side.cidr, strict=False).hosts())))
    head = [("Address", f"{zone_addr}/30"), ("ListenPort", str(side.port)), ("PrivateKey", side.priv), *side.obf]
    peer = [("PublicKey", side.gw_pub), ("PresharedKey", side.psk), ("AllowedIPs", "0.0.0.0/0"),
            ("PersistentKeepalive", keepalive)]
    return Conf("link", tuple(ConfLine("Interface", 0, k, v) for k, v in head)
                + tuple(ConfLine("Peer", 0, k, v) for k, v in peer))


class Links:
    def __init__(self, store: Store, host: ZoneHost, configs: Configs, peers_st: PeerSt, listening: Listening, *,
                 cidrs: Callable[[], Sequence[object]], channel_port: Callable[[], int],
                 shell: Callable[[], tuple[str, ...]], keypair: Keypair, rand: RandBelow) -> None:
        self._store: Final = store
        self._host: Final = host
        self._configs: Final = configs
        self._peers_st: Final = peers_st
        self._listening: Final = listening
        self._cidrs: Final = cidrs
        self._channel_port: Final = channel_port
        self._shell: Final = shell
        self._keypair: Final = keypair
        self._rand: Final = rand

    def _free_port(self, taken: set[int]) -> int:
        busy = {int(p) for p in self._listening()} | taken
        st = self._peers_st()
        busy |= {int(p) for p in (st.ports if st is not None else ())}   # клоны займут их у хоста при переезде
        for _ in range(PORT_TRIES):
            port = PORT_LO + self._rand(PORT_HI - PORT_LO)
            if port not in busy:
                return port
        raise NoFreePort()

    def _side_word(self, slot: int, side: Side, host: str, chan: int) -> ZoneSide:
        return ZoneSide(slot, side.pub, host, side.port, side.cidr, chan,
                        tuple(AwgParam(k, v) for k, v in side.obf))

    def put(self, asks: Sequence[ZoneAsk]) -> tuple[ZoneSide, ...]:
        host, chan, keepalive = self._configs.own_host(), int(self._channel_port()), self._configs.keepalive()
        out: list[ZoneSide] = []
        with self._store.lock:
            rec = self._store.get()
            links = dict(rec.links)
            keep: set[int] = set()
            for ask in asks:
                slot, gw_pub, psk = int(ask.slot), str(ask.pub), str(ask.psk)
                if not 1 <= slot <= SLOT_MAX or not gw_pub or not psk:
                    continue
                if not (_KEY.fullmatch(gw_pub) and _KEY.fullmatch(psk)):
                    # ключи называет вторая сторона, а идут они строками в конфиг стороны зоны
                    log.warning("резерв: ключи линка слота %s от второй стороны не по форме — пропущены", slot)
                    continue
                keep.add(slot)
                side = links.get(slot)
                if side is None:
                    priv, pub = self._keypair()
                    side = Side(str(priv), str(pub), self._free_port({s.port for s in links.values()}),
                                cidr_for(self._cidrs(), slot), obfuscation(self._rand), gw_pub, psk)
                else:
                    side = replace(side, gw_pub=gw_pub, psk=psk)
                links[slot] = side
                self._host.link_put(iface(slot), conf_of(side, keepalive))
                out.append(self._side_word(slot, side, host, chan))
            for slot in [s for s in links if s not in keep]:
                self._remove(slot)
                links.pop(slot)
            self._store.put(rec.with_links(links))
        if not out and not links:
            return ()
        try:
            self._shell()
        except (ZoneRefused, HostRefused) as e:
            log.warning("резерв: оболочка зоны не поднялась: %s", e)
        log.info("резерв: стороны зоны для слотов основы: %s", ", ".join(str(s.slot) for s in out) or "нет")
        return tuple(out)

    def _remove(self, slot: int) -> None:
        try:
            self._host.link_del(iface(slot))             # интерфейса в зоне нет — не отказ: снимать нечего
        except HostRefused as e:
            log.info("резерв: сторона линка слота %s в зоне не снята: %s", slot, e)

    def sides(self) -> tuple[ZoneSide, ...]:
        rec = self._store.get()
        host, chan = self._configs.own_host(), int(self._channel_port())
        return tuple(self._side_word(slot, side, host, chan) for slot, side in sorted(rec.links.items()))

    def present(self) -> tuple[int, ...]:
        """Слоты, у которых есть сторона; запись не по форме — пусто (строка журнала)."""
        try:
            return tuple(sorted(self._store.get().links))
        except RecordBroken:
            log.error("резерв: запись сторон линков зоны не по форме")
            return ()

    def rx(self, slot: int) -> int | None:
        try:
            if int(slot) not in self._store.get().links:
                return None
            peers = self._host.iface_show(iface(slot))
        except (RecordBroken, HostRefused):
            return None
        return sum(int(p.rx) for p in peers)

    def ports(self) -> tuple[Port, ...]:
        try:
            rec = self._store.get()
        except RecordBroken:
            raise FactsUnknown() from None
        return tuple(Port(s.port) for _, s in sorted(rec.links.items()))

    def drop(self) -> None:
        """Удаление пары: стороны зоны, их конфиги и запись — прочь. Повтор после снятия ничего не зовёт: сторон уже
        нет в записи."""
        with self._store.lock:
            try:
                links = self._store.get().links
            except RecordBroken:
                links = {}
            for slot in sorted(links):
                self._remove(slot)
            self._store.drop()


__all__ = ["Keypair", "Links", "NoFreePort", "OBF_KEYS", "RandBelow", "SLOT_MAX", "cidr_for", "conf_of", "iface",
           "obfuscation"]
