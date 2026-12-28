"""Повторное разрешение имён Endpoint аплинка и линка шлюза.

Ядро хранит числовой адрес. Если за именем переехал сервер и рукопожатие устарело, такт снова спрашивает
системный резолвер и меняет адрес живого пира через `iface.peer_endpoint_live`. Конфиг и юнит не трогаются.
Ручное обращение `follow()` обслуживает только аплинк.

Туннель молчит, а адрес менять не на что (прежний или имя не разрешилось) — новый исходный порт (`iface.rebind`). Роутер, перезагрузившись, может запомнить
соединение, начатое до того, как поднялся его выход наружу, без подмены адреса: ответы по такой записи не приходят, а
повторы рукопожатия с того же порта не дают ей истечь — туннель молчал бы до перезапуска шлюза, и с аплинком без DNS
стояла бы вся локальная сеть. Порт меняется, пока туннель молчит, снова и снова: новое соединение могло начаться так же
рано. Порт, закреплённый в конфиге, не трогается.

Почти всегда оба туннеля живы, и такту нужно только это: рукопожатия аплинка и линка он берёт одним чтением на все
интерфейсы. Общее чтение решает лишь то, что в нём названо: не ответило или интерфейса в нём нет — тот спрашивается
поимённо, как у ручного обращения, а линк, чьё рукопожатие в нём не свежо, читается заново со своим пиром и адресом.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Final, Protocol

from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.lock import ApplyLock
from awgbot.agent.gw.host.model import UPLINK_STALE_S, Followed
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.common import nets, srvaddr
from awgbot.common.backoff import jitter
from awgbot.core.link.model import GwEnv
from awgbot.core.iface.model import PeerState

log = logging.getLogger("awgbot.gateway")

RESOLVE_S: Final = 3.0                 # потолок разрешения имени Endpoint
# новый исходный порт: первый — через столько после порога молчания (180 с), следующие — пока молчит; со сдвигом
REBIND_FIRST_S: Final = 120.0
REBIND_EVERY_S: Final = 300.0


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
    def __init__(self, *, rig: Rig, ifaces: Ifaces, lock: ApplyLock, names: Names, clock: Clock, prober: Prober,
                 monotonic: Callable[[], float] = time.monotonic, spread: Callable[[float], float] = jitter) -> None:
        self._rig: Final = rig
        self._ifaces: Final = ifaces
        self._lock: Final = lock
        self._names: Final = names
        self._clock: Final = clock
        self._prober: Final = prober
        self._monotonic: Final = monotonic
        self._spread: Final = spread
        self._rebind_at: dict[str, float] = {}   # молчащий интерфейс → когда сменить порт
        self._rebound: set[str] = set()          # кому порт уже меняли за это молчание: в журнал — один раз
        self._ip_told: set[str] = set()          # аплинк, о котором сказано «Endpoint — адрес»: раз за запуск

    def tick(self) -> None:
        env = reads.env(self._rig)                        # окружение обвязки — одно чтение на такт, на оба интерфейса
        seen = reads.seen_all(self._ifaces)               # рукопожатия — тоже одно, на аплинк и линк
        iface, got = self._by_cache(link=reads.link_if(env), seen=seen)
        if iface and (got.state == "same" or got.why in ("ip", "unresolved")):
            self._rebind(iface, label="аплинк")
        else:
            self._spoke(iface)
        self._follow_link(env, seen)

    def follow(self) -> Followed:
        return self._by_cache()[1]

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

    def _spoke(self, iface: str) -> None:
        """Молчание кончилось или его не узнать, либо адрес только что сменён: срок смены порта — заново."""
        self._rebind_at.pop(iface, None)
        self._rebound.discard(iface)

    def _rebind(self, iface: str, *, label: str) -> None:
        """Туннель молчит, адрес менять не на что: в свой срок — новый исходный порт. Замок применения не берётся:
        смена порта не трогает ни конфига, ни ключей, а документу сервера занятый замок стоил бы повтора."""
        now = self._monotonic()
        if now < self._rebind_at.setdefault(iface, now + self._spread(REBIND_FIRST_S)):
            return
        if self._lock.locked():
            return                                        # применяется документ: он и сам меняет туннель
        self._rebind_at[iface] = now + self._spread(REBIND_EVERY_S)
        first, level = iface not in self._rebound, logging.DEBUG
        self._rebound.add(iface)
        try:
            if self._ifaces.rebind(iface):
                level = logging.INFO if first else level
                log.log(level, "%s %s: молчит — новый исходный порт, дальше — раз в несколько минут", label, iface)
        except HostRefused as e:
            log.log(logging.WARNING if first else level, "%s %s: исходный порт не сменён: %s", label, iface, e)

    # ── такт ────────────────────────────────────────────────────────────────
    def _by_cache(self, *, link: str | None = None, seen: reads.SeenAll | None = None) -> tuple[str, Followed]:
        """(аплинк — пусто, если его нет, исход перерезолва). `seen` — рукопожатия, прочитанные тактом."""
        iface = self._prober.uplink_if(link=link)
        if not iface:
            return "", Followed("skip", "no_uplink")
        hs, age = reads.handshake_seen(self._ifaces, iface, seen or {}, self._clock, UPLINK_STALE_S)
        if hs in ("fresh", "stale") and age is not None and age < UPLINK_STALE_S:
            return iface, Followed("fresh")
        if hs == "absent":
            return iface, Followed("skip", "no_uplink")
        if hs == "unknown":
            return iface, Followed("skip")                       # ядро не ответило: не «мёртв», решать не по чему
        host, port = self._conf()
        if not host or not port:
            return iface, Followed("skip", "no_uplink")
        if nets.is_ip(host):
            return iface, self._ip_endpoint(iface, host)
        ip = self._names.resolve4(host, RESOLVE_S)
        if not ip:
            return iface, Followed("skip", "unresolved")
        live, pub = self._peer(iface)
        if live == ip:
            return iface, Followed("same")
        if not pub:
            return iface, Followed("skip", "no_uplink")
        if not self._set(iface, pub, ip, port):
            return iface, Followed("skip", "set_failed")
        log.info("аплинк %s: адрес %s переехал — Endpoint %s:%s", iface, host, ip, port)
        return iface, Followed("set")

    def _link_fresh(self, at: int | None) -> bool:
        """Свежесть — как у `srvaddr.fresh_host`: рукопожатие «из будущего» (часы перевели назад) свежим не считается."""
        return at is not None and 0 <= self._clock.now().timestamp() - at <= srvaddr.FRESH_S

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
        if self._link_fresh(peer.handshake):
            self._spoke(iface)
            return None
        try:
            conf = self._rig.gw_link_get("link")
        except HostRefused:
            return None
        host, port = reads.conf_endpoint(conf)
        if conf is None or not host:
            return None
        pub = next((line.value for line in conf.lines if line.section == "Peer" and line.key == "PublicKey"), "")
        if pub != peer.pub:
            return None
        return _LinkTarget(iface, pub, host, port, peer.endpoint)

    def _follow_link(self, env: GwEnv | None, seen: reads.SeenAll) -> None:
        if self._lock.locked():
            return
        mine = seen.get(reads.link_if(env), ()) if env is not None else ()
        if len(mine) == 1 and self._link_fresh(mine[0].at):
            self._spoke(str(mine[0].iface))               # новое чтение свежее не состарит: пир и адрес не нужны
            return
        target = self._link_target(env)
        if target is None:
            return
        fixed = nets.is_ip(target.host)
        ip = target.host if fixed else srvaddr.unicast(self._names.resolve4(target.host, RESOLVE_S))
        if fixed or not ip or ip == srvaddr.split(target.endpoint)[0]:
            self._rebind(target.iface, label="линк")
            return
        # DNS может идти параллельно с применением документа. Сверяем живой пир и конфиг под замком записи.
        if not self._lock.acquire(blocking=False):
            return
        try:
            if self._link_target(env) == target and self._set(target.iface, target.pub, ip, target.port, label="линк"):
                self._spoke(target.iface)
                log.info("линк %s: адрес %s переехал — Endpoint %s:%s", target.iface, target.host, ip, target.port)
        finally:
            self._lock.release()


def _of(peers: tuple[PeerState, ...]) -> tuple[str, str]:
    """(хост второй стороны первого пира, у которого он есть, ключ первого пира); пиров нет — пусто."""
    live = next((srvaddr.split(p.endpoint)[0] for p in peers if p.endpoint), "")
    return live, (str(peers[0].pub) if peers else "")


__all__ = ["Follower", "Names", "REBIND_EVERY_S", "REBIND_FIRST_S", "RESOLVE_S"]
