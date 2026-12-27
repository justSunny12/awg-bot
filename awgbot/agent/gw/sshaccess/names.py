"""names.py — сеть модуля gw.sshaccess: разрешение имён списка входа и хоста сервера из процесса агента (порт сборки
`common/names.Names`).

`Dns.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом, не уложился в
`model.RESOLVE_S` или имя не по форме — `OSError` (в том числе `TimeoutError`): исключение другого вида ушло бы мимо
обработчиков и сорвало бы замер монитора. Память ответов и «DNS молчит — прежний ответ» — у модуля
(`common/names.Remembered`); прежнего ответа нет — держатся адреса, записанные в `firewall.env` прошлым удачным
разрешением.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.sshaccess.model import RESOLVE_S
from awgbot.common.names import Ask, ask_any, lookup, plain


class Dns:
    """`lookup` — системный резолвер (`socket.getaddrinfo`); тестам — свой."""

    def __init__(self, *, timeout: float = RESOLVE_S, lookup: Ask = ask_any) -> None:
        self._timeout: Final = float(timeout)
        self._ask: Final = lookup

    def resolve(self, name: str) -> list[str]:
        return plain(lookup(name, self._ask, timeout=self._timeout, thread="awg-gw-names"))


__all__ = ["Dns"]
