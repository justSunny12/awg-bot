"""core.py — сторона хоста модуля traffic над клиентом службы хоста."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.host import HostClient
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import AcctDevices, AcctImage, AcctLinks, AcctSubnets
from awgbot.proto.types import Addr4


class Core:
    def __init__(self, host: HostClient) -> None:
        self._fw: Final = host.of("fw", fw_api.Api)

    def acct_get(self) -> AcctImage | None:
        return self._fw.acct_get()

    def acct_put(self, links: AcctLinks, subnets: AcctSubnets, pair_peer4: Addr4 | None,
                 devices: AcctDevices) -> bool:
        return bool(self._fw.acct_put(links, subnets, pair_peer4, devices))


__all__ = ["Core"]
