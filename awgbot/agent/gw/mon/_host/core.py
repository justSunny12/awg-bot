"""core.py — сторона хоста модуля gw.mon над клиентом службы хоста."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.host import HostClient
from awgbot.core.host import api as host_api
from awgbot.core.host.model import AwgGen
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import UnitState

LINK_UNIT: Final = "awg-link-gw.service"     # юнит обвязки шлюза


class Core:
    def __init__(self, host: HostClient) -> None:
        self._host: Final = host.of("host", host_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)

    def awg_gen(self) -> AwgGen:
        return self._host.awg_gen()

    def link_unit(self) -> UnitState:
        return self._unit.state(LINK_UNIT)


__all__ = ["Core"]
