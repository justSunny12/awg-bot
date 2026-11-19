"""core.py — сторона хоста модуля gw.svc над клиентом службы хоста."""
from __future__ import annotations

import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.core.dns import api as dns_api
from awgbot.core.dns.model import MdnsFound, Qtype, SmbService
from awgbot.core.job.model import JobHow
from awgbot.core.lan import api as lan_api
from awgbot.core.lan.model import DOMAIN_S
from awgbot.core.model import Ran
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import UnitState
from awgbot.proto.types import Net4

AVAHI_UNIT: Final = "avahi-daemon.service"
SERVICE: Final = "_smb._tcp"


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._dns: Final = host.of("dns", dns_api.Api)
        self._lan: Final = host.of("lan", lan_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)
        self._monotonic: Final = monotonic

    def browse_ready(self) -> bool:
        return bool(self._dns.mdns_ready())

    def browse(self) -> Sequence[MdnsFound]:
        return tuple(self._dns.mdns_browse(SERVICE))

    def put(self, services: Sequence[SmbService], nets: Sequence[str]) -> Ran[JobHow]:
        started = self._lan.services_put(tuple(services), tuple(Net4(n) for n in nets))
        job = wait(self._client, started, DOMAIN_S, monotonic=self._monotonic)
        return job.ran if job.ran is not None else Ran[JobHow](end="timeout")

    def query(self, name: str, qtype: Qtype) -> Sequence[str]:
        return tuple(str(x) for x in self._dns.query_local(name, qtype, "IN"))

    def avahi(self) -> UnitState:
        return self._unit.state(AVAHI_UNIT)


__all__ = ["AVAHI_UNIT", "Core", "SERVICE"]
