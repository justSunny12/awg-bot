"""_net.py — сеть модуля firewall: разрешение имён списка входа из процесса агента (порт сборки `common/names.Names`).

`Dns.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом, не уложился в
`TIMEOUT` или имя не по форме — `OSError` (в том числе `TimeoutError`). Память ответов и «DNS молчит — прежний ответ»
держит сам модуль (`common/names.Remembered`), не порт.
"""
from __future__ import annotations

from typing import Final

from awgbot.common.names import ask_any, lookup, plain


TIMEOUT: Final = 3.0                     # с на имя


class Dns:
    def __init__(self, *, timeout: float = TIMEOUT) -> None:
        self._timeout: Final = float(timeout)

    def resolve(self, name: str) -> list[str]:
        return plain(lookup(name, ask_any, timeout=self._timeout, thread="awg-fw-names"))


__all__ = ["Dns", "TIMEOUT"]
