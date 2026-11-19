"""addr.py — адреса для записи: свой публичный адрес (резолв с памятью процесса), адрес второго сервера и адреса,
по которым этот сервер доказанно видят (вторая сторона и свои шлюзы на связи).

Свой адрес — собственный адрес сервера (`configs.own_host()`) системным резолвером; адрес IPv4 вместо имени — как
есть. Резолв не чаще `OWN_IP_TTL_S`; не определился и прежнего нет — снова не чаще `OWN_IP_RETRY_S`. Не удался —
прежний из памяти процесса того же имени, затем последний успешный из строки автомата (`OwnSeen` того же имени):
свой адрес меняется редко, а смена записи на себя иначе молча пропускалась бы. Ничего не пишет: новый адрес строке
автомата отдаёт исход `Call(OwnIp)`.
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.reserve.record.api import Resolve
from awgbot.agent.reserve.record.model import OWN_IP_RETRY_S, OWN_IP_TTL_S
from awgbot.agent.reserve.record.needs import Configs, PairStore, Session, Slots
from awgbot.agent.reserve.record.table_model import OwnSeen
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.agent.reserve")

RESOLVE_S: Final = 3.0                   # резолв своего адреса и адреса второго сервера — не дольше


def as4(text: object) -> Addr4 | None:
    """Строка — адрес IPv4 (каноническая запись), иначе `None`."""
    try:
        return Addr4(str(ipaddress.IPv4Address(str(text or "").strip())))
    except ValueError:
        return None


def is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text.strip())
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class _Seen:
    host: str
    ip: Addr4 | None                     # что отдали (резолв или прежний)
    fresh: bool                          # `ip` — итог резолва, а не прежний
    at: float


class Addrs:
    def __init__(self, configs: Configs, session: Session, pair: PairStore, slots: Slots, resolve: Resolve, *,
                 monotonic: Callable[[], float], last: Callable[[], OwnSeen | None]) -> None:
        """`last` — последний успешный резолв своего адреса из строки автомата `record`."""
        self._configs: Final = configs
        self._session: Final = session
        self._pair: Final = pair
        self._slots: Final = slots
        self._resolve: Final = resolve
        self._monotonic: Final = monotonic
        self._last: Final = last
        self._lock: Final = threading.Lock()
        self._seen: _Seen | None = None

    def own_host(self) -> str:
        return str(self._configs.own_host() or "").strip()

    def _first(self, host: str) -> Addr4 | None:
        for got in self._resolve(host, RESOLVE_S):
            ip = as4(got)
            if ip is not None:
                return ip
        return None

    def _own(self) -> tuple[str, Addr4 | None, bool]:
        """(имя, адрес, итог ли это резолва) по правилам шапки."""
        host = self.own_host()
        if not host:
            return "", None, False
        if is_ip(host):
            return host, as4(host), True
        with self._lock:
            seen = self._seen
            now = self._monotonic()
            if seen is not None and seen.host == host and \
                    now - seen.at < (OWN_IP_TTL_S if seen.ip is not None else OWN_IP_RETRY_S):
                return host, seen.ip, seen.fresh
            ip = self._first(host)
            fresh = ip is not None
            if ip is None:
                ip = seen.ip if seen is not None and seen.host == host else None
                if ip is None:
                    last = self._last()
                    ip = last.ip if last is not None and last.host == host else None
                if ip is not None:
                    log.warning("резерв: собственный адрес сервера не разрешается — беру прежний: %s", ip)
            self._seen = _Seen(host, ip, fresh, now)
            return host, ip, fresh

    def own_ip(self) -> Addr4 | None:
        return self._own()[1]

    def own_resolved(self) -> tuple[str, Addr4 | None]:
        """Исход `Call(OwnIp)`: имя и итог резолва (по тем же срокам); прежний адрес исходом не становится."""
        host, ip, fresh = self._own()
        return host, ip if fresh else None

    def peer_ip(self) -> Addr4 | None:
        """Собственный адрес второго сервера из её последнего `st`, иначе из строки пары; имя — системным резолвером."""
        st = self._session.peer_st()
        host = str(st.host if st is not None else "").strip()
        if not host:
            peer = self._pair.peer()
            host = str(peer.host if peer is not None else "").strip()
        if not host:
            return None
        if is_ip(host):
            return as4(host)
        return self._first(host)

    def proved(self) -> tuple[Addr4, ...]:
        """Адреса, по которым этот сервер видят: вторая сторона (`st.you` её последнего `st`) и свои шлюзы на связи
        (`srv_ep` канала — за ним рукопожатие линка слота). По возрастанию, без повторов."""
        out: set[Addr4] = set()
        st = self._session.peer_st()
        you = as4(st.you) if st is not None else None
        if you is not None:
            out.add(you)
        for slot in self._slots.list():
            ch = self._slots.channel(slot.id)
            if ch.online and ch.srv_ep is not None:
                ep = as4(ch.srv_ep)
                if ep is not None:
                    out.add(ep)
        return tuple(sorted(out, key=lambda a: ipaddress.IPv4Address(a)))


__all__ = ["Addrs", "RESOLVE_S", "as4", "is_ip"]
