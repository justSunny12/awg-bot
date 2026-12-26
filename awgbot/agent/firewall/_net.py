"""_net.py — сеть модуля firewall: разрешение имён списка входа из процесса агента (порт сборки).

`Names.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом, не
уложился в `TIMEOUT` или имя не по форме — `OSError` (в том числе `TimeoutError`). Память ответов и «DNS молчит — прежний ответ»
держит сам модуль (`spec/resolve.py`), не порт. Исполнение — `Dns`: у `getaddrinfo` своего срока нет
(системный — по 5 с на каждый сервер `resolv.conf`), поэтому запрос идёт в отдельном потоке, а просроченный
бросается: поток-демон отвиснет сам и выход процесса не держит (`common/deadline.bounded`).
"""
from __future__ import annotations

import socket
from typing import Final, Protocol

from awgbot.common.deadline import Late, bounded


TIMEOUT: Final = 3.0                     # с на имя


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса имени по строкам; не ответил — `OSError`."""
        ...


class Dns:
    def __init__(self, *, timeout: float = TIMEOUT) -> None:
        self._timeout: Final = float(timeout)

    def resolve(self, name: str) -> list[str]:
        try:
            infos = bounded(socket.getaddrinfo, name, None, 0, 0, socket.IPPROTO_TCP, timeout=self._timeout,
                            name="awg-fw-names")
        except Late:
            raise TimeoutError(f"{name}: DNS не ответил за {self._timeout:g} с") from None
        except UnicodeError as e:
            raise OSError(f"{name}: имя не по форме") from e   # пустая или длинная метка: кодек отверг до запроса
        return sorted({str(i[4][0]).split("%")[0] for i in infos})


__all__ = ["Dns", "Names", "TIMEOUT"]
