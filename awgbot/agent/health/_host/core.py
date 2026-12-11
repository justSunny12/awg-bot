"""core.py — сторона хоста модуля health над клиентом службы хоста."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.host import HostClient
from awgbot.core.host import api as host_api
from awgbot.core.host.model import AwgModule, Boot, Kernels, Metrics, Smart
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import UnitName, UnitState


class Core:
    def __init__(self, host: HostClient) -> None:
        self._host: Final = host.of("host", host_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)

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

    def unit_state(self, name: UnitName) -> UnitState:
        return self._unit.state(name)


__all__ = ["Core"]
