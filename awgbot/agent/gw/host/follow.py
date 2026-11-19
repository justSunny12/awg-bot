"""follow.py — перерезолв аплинка: адрес сервера за именем переехал — аплинк идёт на новый адрес.

Аплинк — обычный пир интерфейса AWG сервера: его `Endpoint` в конфиге — имя, а ядро разрешает имя один раз, при
подъёме. Пока сервер жив, этого хватает; с резервом запись имени переезжает на другой хост, и аплинк со старым
адресом молчал бы до перезапуска. Поэтому такт: нет рукопожатия дольше `UPLINK_STALE_S` — разрешить имя заново
(потолок `RESOLVE_S`), адрес другой — адрес второй стороны пира на живом интерфейсе (`iface.peer_endpoint_live`),
без перезапуска. Работает и без пары — любой переезд имени. Строка журнала, событий нет.

Адрес, поставленный по записи у авторитетного сервера (повод называет сторона резерва), «приколот» на TTL
записи (не меньше `PIN_MIN_S`): кэш системного резолвера до тех пор может отдавать прежний адрес, и такт вернул
бы аплинк на него. Прикол — ключ состояния (адрес и срок по часам стены): перезапуск агента в окно TTL его не
теряет. `Endpoint` — адрес, а не имя: переезжать некуда, строка журнала один раз за запуск.

Резолв имени и чтение записи у авторитетного сервера — шов сети `Names` (аргумент сборки).

Повод резерва закрывается окончательным `skip{no_uplink}` (повторять его незачем), поэтому по записи «не узнать»
не становится «аплинка нет»: служба хоста не ответила (интерфейс аплинка, его конфиг или пиры не прочитаны) —
`skip` без кода, повод остаётся и придёт снова. `no_uplink` — только когда аплинка нет: интерфейса (или его конфига,
или строки `Endpoint`) нет либо пиров у него в ядре нет.
"""
from __future__ import annotations

import logging
import threading
from typing import Final, Protocol

from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.model import UPLINK_STALE_S, Followed
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import Pin, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.common import nets, srvaddr
from awgbot.core.iface.model import PeerState
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.gateway")

RESOLVE_S: Final = 3.0                 # потолок разрешения имени Endpoint
PIN_MIN_S: Final = 300                 # прикол по записи держится не меньше — до TTL кэша резолвера


class Names(Protocol):
    """Сеть наружу модуля: системный резолвер и запись у авторитетного сервера зоны (факт без кэшей)."""

    def resolve4(self, host: str, timeout: float) -> str:
        """Первый IPv4 имени; не разрешилось за `timeout` — пусто."""
        ...

    def authoritative(self, name: str) -> tuple[tuple[str, ...], int] | None:
        """Адреса записи A имени у авторитетного сервера зоны и её TTL, с; не прочиталась — `None`."""
        ...


class Follower:
    def __init__(self, *, host: Host, store: Store, names: Names, clock: Clock, prober: Prober) -> None:
        self._host: Final = host
        self._store: Final = store
        self._names: Final = names
        self._clock: Final = clock
        self._prober: Final = prober
        self._lock: Final = threading.Lock()     # такт и повод резерва — разные потоки
        self._ip_told: set[str] = set()          # аплинк, о котором сказано «Endpoint — адрес»: раз за запуск
        self._pin_told: set[tuple[str, str]] = set()   # (аплинк, адрес кэша) — строка журнала один раз на прикол

    def tick(self) -> None:
        self.follow()

    def follow(self, name: str = "", expect: Addr4 | None = None) -> Followed:
        if name or expect is not None:
            return self._by_record(name, expect)
        return self._by_cache()

    # ── общее ───────────────────────────────────────────────────────────────
    def _conf(self) -> tuple[str, int]:
        """(хост, порт) `Endpoint` стоящего конфига аплинка; не прочитан — ("", 0)."""
        return reads.conf_endpoint(reads.uplink_conf(self._host))

    def _peer(self, iface: str) -> tuple[str, str]:
        """(хост второй стороны в ядре, ключ пира) одним чтением; не узнать — пусто."""
        try:
            peers = self._host.show(iface)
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
            self._host.peer_endpoint_live(iface, pub, f"{ip}:{port}")
        except HostRefused as e:
            log.warning("аплинк %s: адрес %s:%s не применился: %s", iface, ip, port, e)
            return False
        return True

    # ── такт ────────────────────────────────────────────────────────────────
    def _by_cache(self) -> Followed:
        iface = self._prober.uplink_if()
        if not iface:
            return Followed("skip", "no_uplink")
        hs, age = reads.handshake(self._host, iface, self._clock, UPLINK_STALE_S)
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
        if self._pinned(iface, ip):
            return Followed("skip", "pinned")
        live, pub = self._peer(iface)
        if live == ip:
            return Followed("same")
        if not pub:
            return Followed("skip", "no_uplink")
        if not self._set(iface, pub, ip, port):
            return Followed("skip", "set_failed")
        log.info("аплинк %s: адрес %s переехал — Endpoint %s:%s", iface, host, ip, port)
        return Followed("set")

    # ── повод резерва: запись у авторитетного сервера ───────────────────────
    def _by_record(self, name: str, expect: Addr4 | None) -> Followed:
        """Endpoint аплинка — по записи `name` у авторитетного сервера, если она даёт `expect` (адрес второго
        сервера при переезде, основы при возврате), а не по кэшу резолвера. Условия: Endpoint в конфиге — имя и
        совпадает с `name`. Не узнать — `skip` без кода (см. шапку)."""
        try:
            iface = self._prober.uplink_if_strict()
        except HostRefused as e:
            log.info("аплинк: интерфейс не прочитан — перерезолв по записи отложен: %s", e)
            return Followed("skip")
        if not iface:
            return Followed("skip", "no_uplink")
        try:
            conf = self._host.gw_link_get("uplink")
        except HostRefused as e:
            log.info("аплинк %s: конфиг не прочитан — перерезолв по записи отложен: %s", iface, e)
            return Followed("skip")
        host, port = reads.conf_endpoint(conf)
        if not host or not port:
            return Followed("skip", "no_uplink")
        if nets.is_ip(host):
            return self._ip_endpoint(iface, host)
        if not name or host.lower().rstrip(".") != name.lower().rstrip("."):
            return Followed("skip", "name")
        if expect is None or not nets.is_ipv4(str(expect)):
            return Followed("skip", "not_expected")
        ip = str(expect)
        got = self._names.authoritative(name)
        if got is None:
            log.info("аплинк %s: запись %s у авторитетного сервера не прочитана", iface, name)
            return Followed("skip", "unresolved")
        addrs, ttl = got
        if ip not in addrs:
            return Followed("skip", "not_expected")
        try:
            live, pub = _of(self._host.show(iface))
        except HostRefused as e:
            log.info("аплинк %s: пиры не прочитаны — перерезолв по записи отложен: %s", iface, e)
            return Followed("skip")
        if live == ip:
            self._pin(iface, ip, ttl)
            return Followed("same")
        if not pub:
            return Followed("skip", "no_uplink")              # пиров в ядре нет
        if not self._set(iface, pub, ip, port):
            return Followed("skip", "set_failed")
        self._pin(iface, ip, ttl)
        log.info("аплинк %s: Endpoint по записи у авторитетного сервера — %s", iface, ip)
        return Followed("set")

    # ── прикол ──────────────────────────────────────────────────────────────
    def _pin(self, iface: str, ip: str, ttl: int) -> None:
        """Адрес подтверждён записью: кэш резолвера с прежним ответом живёт до TTL — до тех пор такт его не
        ставит."""
        span = float(max(int(ttl or 0), PIN_MIN_S))
        with self._lock:
            pins = self._store.pins()
            pins[iface] = Pin(ip=ip, until=self._clock.now().timestamp() + span, span=span)
            self._store.pins_put(pins)
            self._pin_told.clear()

    def _pinned(self, iface: str, ip: str) -> bool:
        """Кэш даёт `ip`, а аплинк приколот к другому адресу по записи — не трогать."""
        with self._lock:
            pins = self._store.pins()
            pin = pins.get(iface)
            if pin is None:
                return False
            left = pin.until - self._clock.now().timestamp()
            if left <= 0 or left > pin.span:          # срок вышел; больше срока — часы ушли назад, срок не доверен
                pins.pop(iface, None)
                self._store.pins_put(pins)
                return False
            if ip == pin.ip:
                return False
            if (iface, ip) in self._pin_told:
                return True
            self._pin_told.add((iface, ip))
        log.info("аплинк %s: кэш резолвера даёт %s, а запись у авторитетного сервера — %s; адрес не меняю до "
                 "истечения TTL", iface, ip, pin.ip)
        return True


def _of(peers: tuple[PeerState, ...]) -> tuple[str, str]:
    """(хост второй стороны первого пира, у которого он есть, ключ первого пира); пиров нет — пусто."""
    live = next((srvaddr.split(p.endpoint)[0] for p in peers if p.endpoint), "")
    return live, (str(peers[0].pub) if peers else "")


__all__ = ["Follower", "Names", "PIN_MIN_S", "RESOLVE_S"]
