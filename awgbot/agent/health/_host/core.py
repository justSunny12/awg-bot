"""core.py — сторона хоста модуля health над клиентом службы хоста."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.host import HostClient
from awgbot.core.host import api as host_api
from awgbot.core.host.model import AwgModule, Boot, Kernels, Metrics, Smart


class Core:
    def __init__(self, host: HostClient) -> None:
        self._host: Final = host.of("host", host_api.Api)

    def boot(self) -> Boot:
        return self._host.boot()

    def metrics(self) -> Metrics:
        return self._host.metrics()

    def awg_module(self) -> AwgModule:
        return self._host.awg_module()

    def throttled(self) -> int | None:
        got = self._host.throttled()
        return None if got is None else int(got)

    def smart(self, dev: str) -> Smart | None:
        return self._host.smart(dev)

    def kernels(self) -> Kernels:
        return self._host.kernels()


__all__ = ["Core"]
