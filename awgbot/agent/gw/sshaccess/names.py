"""names.py — сеть модуля gw.sshaccess: разрешение имён списка входа и хоста сервера из процесса агента.

`Names.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом или не уложился
в `model.RESOLVE_S` — `OSError` (в том числе `TimeoutError`). Исполнение — `Dns`: у `getaddrinfo` своего срока нет
(системный — по 5 с на каждый сервер `resolv.conf`), поэтому запрос идёт в отдельном потоке, а просроченный
бросается.

`Remembered` — память ответов на `TTL`: такт монитора, экран и правка списка спрашивают одно и то же, а резолвер
спрашивать на каждое чтение незачем. DNS не ответил — прежний ответ, пусть и просроченный: моргнувший резолвер не
должен запереть администратора снаружи; прежнего нет — пусто (имя «не разрешается», держатся адреса, записанные в
`firewall.env` прошлым удачным разрешением). Неответ не запоминается. Часы — монотонные часы сборки.
"""
from __future__ import annotations

import socket
import threading
from concurrent import futures
from typing import Callable, Final, Protocol

from awgbot.agent.gw.sshaccess.model import RESOLVE_S

TTL: Final = 15 * 60                     # с — сколько ответ годен без нового запроса


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса имени по строкам; не ответил — `OSError`."""
        ...


class Dns:
    def __init__(self, *, timeout: float = RESOLVE_S) -> None:
        self._timeout: Final = float(timeout)
        self._pool: Final = futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="awg-gw-ssh-names")

    def resolve(self, name: str) -> list[str]:
        fut = self._pool.submit(socket.getaddrinfo, name, None, proto=socket.IPPROTO_TCP)
        try:
            infos = fut.result(timeout=self._timeout)
        except futures.TimeoutError:
            fut.cancel()
            raise TimeoutError(name) from None
        return sorted({str(i[4][0]).split("%")[0] for i in infos})


class Remembered:
    def __init__(self, names: Names, *, monotonic: Callable[[], float], ttl: float = TTL) -> None:
        self._names: Final = names
        self._monotonic: Final = monotonic
        self._ttl: Final = float(ttl)
        self._lock: Final = threading.Lock()
        self._memo: dict[str, tuple[float, list[str]]] = {}

    def resolve(self, name: str) -> list[str]:
        now = self._monotonic()
        with self._lock:
            hit = self._memo.get(name)
        if hit is not None and hit[0] > now:
            return list(hit[1])
        try:
            got = sorted({str(a).split("%")[0] for a in self._names.resolve(name)})
        except OSError:
            return list(hit[1]) if hit is not None else []
        with self._lock:
            self._memo[name] = (now + self._ttl, got)
        return list(got)


__all__ = ["Dns", "Names", "Remembered", "TTL"]
