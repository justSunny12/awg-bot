"""srvep.py — адрес сервера, по которому до него дошёл шлюз слота: подстановка в документ этого слота.

Сервер своего публичного адреса после его смены не знает — знает записанный (собственный адрес, иначе адрес для
пользователей). Шлюз, дошедший до сервера по другому адресу (подсказка второго сервера пары), называет его в
снимке полем `srv_ep` — снимок пришёл по каналу, а канал идёт внутри работающего линка: за адресом стоит
рукопожатие на ключах линка. Сервер кладёт его ключом слота и собирает документ ЭТОГО слота с ним (`Endpoint`
линка; хост зонда кворума к серверу резерв берёт из `channel(slot).srv_ep`). Так адрес попадает в конфиги шлюза
обычной доставкой и переживает его перезагрузку; записанный собственный адрес не правится.

Правила ключа `gwlink_srv_ep_N` = `{ip, at, own}`:
- снимок с `srv_ep`, не равным собственному адресу сервера, — ключ кладётся; равным — снимается; снимок без поля и
  «свой адрес не узнать» ключ не трогают (без качелей при откате шлюза);
- `own` — записанный собственный адрес, при котором шлюз доказал свой: подстановка действует, пока записанный тот
  же. Собственный адрес правили — подстановки всех слотов снимаются одной записью (такт `slots.deliver` по правке
  настроек `configs`); шлюз, который до нового адреса не дошёл, откатит линк и снова докажет свой;
- ложный адрес в снимке портит только документ слота, чей шлюз солгал; ключ уходит со слотом и заменой устройства.

Собственный адрес именем разрешается системным резолвером из процесса агента (срок — `RESOLVE_S`, отдельным
потоком: у `getaddrinfo` своего срока нет); ответ помнится, неудача — недолго: вопрос задаётся на каждый снимок.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import threading
from concurrent import futures
from dataclasses import dataclass
from typing import Final

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.agent.slots")

RESOLVE_S: Final = 3.0                   # с — потолок разрешения собственного имени
REMEMBER_S: Final = 600.0                # с — разрешённый адрес помнится
RETRY_S: Final = 60.0                    # с — после неудачи имя не спрашивается снова


@dataclass(frozen=True)
class Seen:
    ip: str                              # где шлюз достучался до сервера
    own_ip: str                          # собственный адрес сервера адресом
    own: str                             # он же, как записан (адрес или имя)


class Resolver:
    """Собственный адрес сервера адресом IPv4: записан адрес — он; имя — разрешённое с памятью; не задан или не
    разрешилось — пусто («не узнать», а не «адреса нет»)."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._lock: Final = threading.Lock()
        self._had: tuple[str, str, float] | None = None
        self._pool: futures.ThreadPoolExecutor | None = None

    def own_ip(self) -> str:
        host = str(self._ctx.configs.own_host() or "").strip()
        if not host:
            return ""
        try:
            return str(ipaddress.IPv4Address(host))
        except ValueError:
            pass
        now = self._ctx.monotonic()
        with self._lock:
            had = self._had
            if had is not None and had[0] == host and now - had[2] < (REMEMBER_S if had[1] else RETRY_S):
                return had[1]
        ip = self._resolve(host)
        with self._lock:
            self._had = (host, ip, now)
        return ip

    def _resolve(self, host: str) -> str:
        with self._lock:
            if self._pool is None:
                self._pool = futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="awg-slots-own")
            pool = self._pool
        fut = pool.submit(socket.getaddrinfo, host, None, socket.AF_INET, socket.SOCK_STREAM)
        try:
            infos = fut.result(timeout=RESOLVE_S)
        except (futures.TimeoutError, OSError, UnicodeError):
            fut.cancel()
            return ""
        for info in infos:
            addr = str(info[4][0])
            try:
                return str(ipaddress.IPv4Address(addr))
            except ValueError:
                continue
        return ""


def judge(ctx: Ctx, resolver: Resolver, snap: Snapshot) -> Seen | None:
    """Что снимок говорит об адресе сервера; `None` — ничего (поля нет) или свой адрес не узнать. До записи
    снимка: имя собственного адреса разрешается в сети, под записью этого не делают."""
    ip = str(snap.srv_ep or "")
    if not ip:
        return None
    own_ip = resolver.own_ip()
    if not own_ip:
        return None
    return Seen(ip, own_ip, str(ctx.configs.own_host() or "").strip())


def put(ctx: Ctx, slot: int, seen: Seen, at: str) -> None:
    """Ключ слота по снимку — в транзакции записи снимка."""
    had = ctx.store.state.obj("gwlink_srv_ep", int(slot))
    if seen.ip == seen.own_ip:
        if had:
            ctx.store.state.drop("gwlink_srv_ep", int(slot))
            log.info("slots: шлюз слота %s на собственном адресе сервера — подстановка адреса снята", slot)
        return
    if had.get("ip") == seen.ip and had.get("own") == seen.own:
        return
    rec: dict[str, Json] = {"ip": seen.ip, "at": at, "own": seen.own}
    ctx.store.state.put_json("gwlink_srv_ep", rec, int(slot))
    log.info("slots: шлюз слота %s достучался по адресу %s — документ слота на нём", slot, seen.ip)


def host(ctx: Ctx, slot: int) -> Addr4 | None:
    """Адрес для `Endpoint` документа слота; `None` — подстановки нет или она доказана при другом записанном
    собственном адресе."""
    rec = ctx.store.state.obj("gwlink_srv_ep", int(slot))
    ip = rec.get("ip")
    if not isinstance(ip, str) or rec.get("own") != str(ctx.configs.own_host() or "").strip():
        return None
    try:
        return Addr4(str(ipaddress.IPv4Address(ip)))
    except ValueError:
        return None


def reset(ctx: Ctx) -> int:
    """Собственный адрес правили: подстановки, доказанные при прежнем, — прочь у всех слотов одной записью."""
    own = str(ctx.configs.own_host() or "").strip()

    def stale() -> list[int]:
        return [r.id for r in ctx.store.rows.all()
                if (rec := ctx.store.state.obj("gwlink_srv_ep", r.id)) and rec.get("own") != own]
    if not stale():
        return 0                                          # пустая запись будила бы чужие такты
    n = 0
    with ctx.store.tx(immediate=True):
        for slot in stale():
            ctx.store.state.drop("gwlink_srv_ep", slot)
            n += 1
    if n:
        log.info("slots: собственный адрес сервера сменился — подстановки адреса шлюзов сняты: %d", n)
    return n


__all__ = ["REMEMBER_S", "RESOLVE_S", "RETRY_S", "Resolver", "Seen", "host", "judge", "put", "reset"]
