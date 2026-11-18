"""_names.py — сеть модуля firewall: разрешение имён списка входа из процесса агента (порт сборки).

`Names.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом или не
уложился в `TIMEOUT` — `OSError` (в том числе `TimeoutError`). Память ответов и «DNS молчит — прежний ответ»
держит сам модуль (`spec/resolve.py`), не порт. Исполнение — `Dns`: у `getaddrinfo` своего срока нет
(системный — по 5 с на каждый сервер `resolv.conf`), поэтому запрос идёт в отдельном потоке, а просроченный
бросается: поток отвиснет сам, ждавший в очереди снимается и свежих не задержит.
"""
from __future__ import annotations

import socket
from concurrent import futures
from typing import Final, Protocol

TIMEOUT: Final = 3.0                     # с на имя


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса имени по строкам; не ответил — `OSError`."""
        ...


class Dns:
    def __init__(self, *, timeout: float = TIMEOUT) -> None:
        self._timeout: Final = float(timeout)
        self._pool: Final = futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="awg-fw-names")

    def resolve(self, name: str) -> list[str]:
        fut = self._pool.submit(socket.getaddrinfo, name, None, proto=socket.IPPROTO_TCP)
        try:
            infos = fut.result(timeout=self._timeout)
        except futures.TimeoutError:
            fut.cancel()
            raise TimeoutError(f"{name}: DNS не ответил за {self._timeout:g} с") from None
        return sorted({str(i[4][0]).split("%")[0] for i in infos})


__all__ = ["Dns", "Names", "TIMEOUT"]
