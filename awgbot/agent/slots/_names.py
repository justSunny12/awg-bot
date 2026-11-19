"""_names.py — сеть модуля slots: разрешение собственного имени сервера в адрес из процесса агента и имя хоста
(порт сборки).

`Names.resolve(name)` — адреса IPv4 имени строками; DNS не ответил, ответил отказом или не уложился в `TIMEOUT` —
`OSError` (в том числе `TimeoutError`). Память ответов держит сама часть (`snapshot/srvep.py`, по монотонным часам
сборки), не порт. Исполнение — `Dns`: у `getaddrinfo` своего срока нет (системный — по 5 с на каждый сервер
`resolv.conf`), поэтому запрос идёт в отдельном потоке, а просроченный бросается: поток отвиснет сам.
"""
from __future__ import annotations

import socket
import threading
from concurrent import futures
from typing import Final, Protocol

TIMEOUT: Final = 3.0                     # с на имя


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса IPv4 имени строками; не ответил — `OSError`."""
        ...

    def hostname(self) -> str:
        """Имя этого хоста, как его знает система (раздел `server` документа шлюзам); не узнать — пусто."""
        ...


class Dns:
    def __init__(self, *, timeout: float = TIMEOUT) -> None:
        self._timeout: Final = float(timeout)
        self._lock: Final = threading.Lock()
        self._pool: futures.ThreadPoolExecutor | None = None

    def resolve(self, name: str) -> list[str]:
        with self._lock:
            if self._pool is None:                        # поток — только когда имя впервые спросили
                self._pool = futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="awg-slots-names")
            pool = self._pool
        fut = pool.submit(socket.getaddrinfo, name, None, socket.AF_INET, socket.SOCK_STREAM)
        try:
            infos = fut.result(timeout=self._timeout)
        except futures.TimeoutError:
            fut.cancel()
            raise TimeoutError(f"{name}: DNS не ответил за {self._timeout:g} с") from None
        except UnicodeError as e:
            raise OSError(f"{name}: имя не по форме") from e
        return [str(i[4][0]) for i in infos]

    def hostname(self) -> str:
        try:
            return socket.gethostname().strip()
        except OSError:
            return ""


__all__ = ["Dns", "Names", "TIMEOUT"]
