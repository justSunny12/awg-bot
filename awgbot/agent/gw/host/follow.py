"""Повторное разрешение имён Endpoint аплинка и линка шлюза.

Ядро хранит числовой адрес. Если за именем переехал сервер и рукопожатие устарело, такт снова спрашивает
системный резолвер и меняет адрес живого пира через `iface.peer_endpoint_live`. Конфиг и юнит не трогаются.
Ручное обращение `follow()` обслуживает только аплинк.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final, Protocol

from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.lock import ApplyLock
from awgbot.agent.gw.host.model import UPLINK_STALE_S, Followed
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.common import nets, srvaddr
from awgbot.core.link.model import GwEnv
from awgbot.core.iface.model import PeerState

log = logging.getLogger("awgbot.gateway")

RESOLVE_S: Final = 3.0                 # потолок разрешения имени Endpoint


class Names(Protocol):
    """Сеть наружу модуля: системный резолвер."""

    def resolve4(self, host: str, timeout: float) -> str:
        """Первый IPv4 имени; не разрешилось за `timeout` — пусто."""
        ...


@dataclass(frozen=True)
class _LinkTarget:
    iface: str
    pub: str
    host: str
    port: int
    endpoint: str | None


class Follower:
    def __init__(self, *, rig: Rig, ifaces: Ifaces, lock: ApplyLock, names: Names, clock: Clock, prober: Prober) -> None:
        self._rig: Final = rig
        self._ifaces: Final = ifaces
        self._lock: Final = lock
        self._names: Final = names
        self._clock: Final = clock
        self._prober: Final = prober
        self._ip_told: set[str] = set()          # аплинк, о котором сказано «Endpoint — адрес»: раз за запуск

    def tick(self) -> None:
        env = reads.env(self._rig)                        # окружение обвязки — одно чтение на такт, на оба интерфейса
        self._by_cache(link=reads.link_if(env))
        self._follow_link(env)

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

    def _set(self, iface: str, pub: str, ip: str, port: int, *, label: str = "аплинк") -> bool:
        try:
            self._ifaces.peer_endpoint_live(iface, pub, f"{ip}:{port}")
        except HostRefused as e:
            log.warning("%s %s: адрес %s:%s не применился: %s", label, iface, ip, port, e)
            return False
        return True

    # ── такт ────────────────────────────────────────────────────────────────
    def _by_cache(self, *, link: str | None = None) -> Followed:
        iface = self._prober.uplink_if(link=link)
        if not iface:
            return Followed("skip", "no_uplink")
        hs, age = reads.handshake(self._ifaces, iface, self._clock, UPLINK_STALE_S, future_stale=True)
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

    def _link_target(self, env: GwEnv | None) -> _LinkTarget | None:
        if env is None:
            return None
        iface = reads.link_if(env)
        try:
            peers = self._ifaces.show(iface)
        except HostRefused:
            return None
        if len(peers) != 1:
            return None
        peer = peers[0]
        # свежесть — как у `srvaddr.fresh_host`: рукопожатие «из будущего» (часы перевели назад) свежим не считается
        if peer.handshake is not None and 0 <= self._clock.now().timestamp() - peer.handshake <= srvaddr.FRESH_S:
            return None
        try:
            conf = self._rig.gw_link_get("link")
        except HostRefused:
            return None
        host, port = reads.conf_endpoint(conf)
        if conf is None or not host or nets.is_ip(host):
            return None
        pub = next((line.value for line in conf.lines if line.section == "Peer" and line.key == "PublicKey"), "")
        if pub != peer.pub:
            return None
        return _LinkTarget(iface, pub, host, port, peer.endpoint)

    def _follow_link(self, env: GwEnv | None) -> None:
        if self._lock.locked():
            return
        target = self._link_target(env)
        if target is None:
            return
        ip = srvaddr.unicast(self._names.resolve4(target.host, RESOLVE_S))
        if not ip or ip == srvaddr.split(target.endpoint)[0]:
            return
        # DNS может идти параллельно с применением документа. Сверяем живой пир и конфиг под замком записи.
        if not self._lock.acquire(blocking=False):
            return
        try:
            if self._link_target(env) == target and self._set(target.iface, target.pub, ip, target.port, label="линк"):
                log.info("линк %s: адрес %s переехал — Endpoint %s:%s", target.iface, target.host, ip, target.port)
        finally:
            self._lock.release()


def _of(peers: tuple[PeerState, ...]) -> tuple[str, str]:
    """(хост второй стороны первого пира, у которого он есть, ключ первого пира); пиров нет — пусто."""
    live = next((srvaddr.split(p.endpoint)[0] for p in peers if p.endpoint), "")
    return live, (str(peers[0].pub) if peers else "")


__all__ = ["Follower", "Names", "RESOLVE_S"]
