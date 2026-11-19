"""core.py — сторона хоста модуля gw.mon над клиентом службы хоста."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.host import HostClient
from awgbot.core.host import api as host_api
from awgbot.core.host.model import AwgGen


class Core:
    def __init__(self, host: HostClient) -> None:
        self._host: Final = host.of("host", host_api.Api)

    def awg_gen(self) -> AwgGen:
        return self._host.awg_gen()


__all__ = ["Core"]
