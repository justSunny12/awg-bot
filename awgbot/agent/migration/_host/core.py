"""core.py — сторона хоста модуля migration над клиентом службы хоста."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.host import HostClient
from awgbot.core.host import api as host_api
from awgbot.core.host.model import AwgGen, PruneHow
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.job import api as job_api
from awgbot.core.model import Ran
from awgbot.core.unit import api as unit_api

AGENT_UNIT: Final = "awg-agent.service"


class Core:
    def __init__(self, host: HostClient) -> None:
        self._host: Final = host.of("host", host_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)
        self._job: Final = host.of("job", job_api.Api)
        self._iface: Final = host.of("iface", iface_api.Api)

    def awg_gen(self) -> AwgGen:
        return self._host.awg_gen()

    def awg_gen_put(self, applied: int, target: int | None) -> bool:
        return bool(self._host.awg_gen_put(applied, target))

    def restart(self) -> None:
        self._unit.restart(AGENT_UNIT)

    def awg_prune(self) -> Ran[PruneHow]:
        return self._host.awg_prune()

    def defining(self) -> bool:
        return any(j.kind == "ifdefine" for j in self._job.running())

    def addrs(self) -> tuple[LinkAddrs, ...]:
        return tuple(self._iface.addrs_all())


__all__ = ["AGENT_UNIT", "Core"]
