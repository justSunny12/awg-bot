"""follow.py — перерезолв аплинка: адрес сервера за именем переехал — аплинк идёт на новый адрес.

Аплинк — обычный пир интерфейса AWG сервера: его `Endpoint` в конфиге — имя, а ядро разрешает имя один раз, при
подъёме. Адрес за именем не меняется — этого хватает; запись имени переехала на другой хост — аплинк со старым
адресом молчал бы до перезапуска. Поэтому такт: нет рукопожатия дольше `UPLINK_STALE_S` — разрешить имя заново
(потолок `RESOLVE_S`), адрес другой — адрес второй стороны пира на живом интерфейсе (`iface.peer_endpoint_live`),
без перезапуска. Работает при любом переезде имени. Строка журнала, событий нет. `Endpoint` — адрес, а не
имя: переезжать некуда, строка журнала один раз за запуск.

Резолв имени — шов сети `Names` (аргумент сборки).
"""
from __future__ import annotations

import logging
from typing import Final, Protocol

from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.model import UPLINK_STALE_S, Followed
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.common import nets, srvaddr
from awgbot.core.iface.model import PeerState

log = logging.getLogger("awgbot.gateway")

RESOLVE_S: Final = 3.0                 # потолок разрешения имени Endpoint


class Names(Protocol):
    """Сеть наружу модуля: системный резолвер."""

    def resolve4(self, host: str, timeout: float) -> str:
        """Первый IPv4 имени; не разрешилось за `timeout` — пусто."""
        ...


class Follower:
    def __init__(self, *, rig: Rig, ifaces: Ifaces, store: Store, names: Names, clock: Clock, prober: Prober) -> None:
        self._rig: Final = rig
        self._ifaces: Final = ifaces
        self._store: Final = store
        self._names: Final = names
        self._clock: Final = clock
        self._prober: Final = prober
        self._ip_told: set[str] = set()          # аплинк, о котором сказано «Endpoint — адрес»: раз за запуск

    def tick(self) -> None:
        self.follow()

    def follow(self) -> Followed:
        return self._by_cache()

    # ── общее ───────────────────────────────────────────────────────────────
    def _conf(self) -> tuple[str, int]:
        """(хост, порт) `Endpoint` стоящего конфига аплинка; не прочитан — ("", 0)."""
        return reads.conf_endpoint(reads.uplink_conf(self._rig))

    def _peer(self, iface: str) -> tuple[str, str]:
        """(хост второй стороны в ядре, ключ пира) одним чтением; не узнать — пусто."""
        try:
            peers = self._ifaces.show(iface)
        except HostRefused:
            return "", ""
        return _of(peers)

    def _ip_endpoint(self, iface: str, host: str) -> Followed:
        if iface not in self._ip_told:
            self._ip_told.add(iface)
            log.warning("аплинк %s: Endpoint — адрес %s, за переездом пользователей не пойдёт", iface, host)
        return Followed("skip", "ip")

    def _set(self, iface: str, pub: str, ip: str, port: int) -> bool:
        try:
            self._ifaces.peer_endpoint_live(iface, pub, f"{ip}:{port}")
        except HostRefused as e:
            log.warning("аплинк %s: адрес %s:%s не применился: %s", iface, ip, port, e)
            return False
        return True

    # ── такт ────────────────────────────────────────────────────────────────
    def _by_cache(self) -> Followed:
        iface = self._prober.uplink_if()
        if not iface:
            return Followed("skip", "no_uplink")
        hs, age = reads.handshake(self._ifaces, iface, self._clock, UPLINK_STALE_S)
        if hs in ("fresh", "stale") and age is not None and age < UPLINK_STALE_S:
            return Followed("fresh")
        if hs == "absent":
            return Followed("skip", "no_uplink")
        if hs == "unknown":
            return Followed("skip")                       # ядро не ответило: не «мёртв», решать не по чему
        host, port = self._conf()
        if not host or not port:
            return Followed("skip", "no_uplink")
        if nets.is_ip(host):
            return self._ip_endpoint(iface, host)
        ip = self._names.resolve4(host, RESOLVE_S)
        if not ip:
            return Followed("skip", "unresolved")
        live, pub = self._peer(iface)
        if live == ip:
            return Followed("same")
        if not pub:
            return Followed("skip", "no_uplink")
        if not self._set(iface, pub, ip, port):
            return Followed("skip", "set_failed")
        log.info("аплинк %s: адрес %s переехал — Endpoint %s:%s", iface, host, ip, port)
        return Followed("set")


def _of(peers: tuple[PeerState, ...]) -> tuple[str, str]:
    """(хост второй стороны первого пира, у которого он есть, ключ первого пира); пиров нет — пусто."""
    live = next((srvaddr.split(p.endpoint)[0] for p in peers if p.endpoint), "")
    return live, (str(peers[0].pub) if peers else "")


__all__ = ["Follower", "Names", "RESOLVE_S"]
