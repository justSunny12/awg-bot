"""_net.py — сеть модуля slots: разрешение собственного имени сервера в адрес из процесса агента и имя хоста
(порт сборки).

`Names.resolve(name)` — адреса IPv4 имени строками; DNS не ответил, ответил отказом или не уложился в `TIMEOUT` —
`OSError` (в том числе `TimeoutError`). Память ответов держит сама часть (`snapshot/srvep.py`, по монотонным часам
сборки), не порт. Порядок адресов — как у резолвера: часть берёт первый годный. Запрос со сроком — `common/names.lookup`.
"""
from __future__ import annotations

import socket
from typing import Final, Protocol

from awgbot.common.names import ask4, lookup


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

    def resolve(self, name: str) -> list[str]:
        return lookup(name, ask4, timeout=self._timeout, thread="awg-slots-names")

    def hostname(self) -> str:
        try:
            return socket.gethostname().strip()
        except OSError:
            return ""


__all__ = ["Dns", "Names", "TIMEOUT"]
