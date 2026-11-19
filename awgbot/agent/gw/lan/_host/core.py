"""core.py — сторона хоста модуля gw.lan над клиентом службы хоста."""
from __future__ import annotations

import tempfile
import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.core.dns import api as dns_api
from awgbot.core.dns.model import Upstream
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import GwLanTable
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.job.model import JobHow
from awgbot.core.lan import api as lan_api
from awgbot.core.lan.model import LISTS_S, FeedName, ListsState
from awgbot.core.link import api as link_api
from awgbot.core.link.model import GwState
from awgbot.core.model import Ran
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import UnitState
from awgbot.proto.types import Fd

RESOLVER_UNIT: Final = "dnsmasq.service"


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._lan: Final = host.of("lan", lan_api.Api)
        self._fw: Final = host.of("fw", fw_api.Api)
        self._iface: Final = host.of("iface", iface_api.Api)
        self._dns: Final = host.of("dns", dns_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)
        self._link: Final = host.of("link", link_api.Api)
        self._monotonic: Final = monotonic

    def lists_refresh(self, from_feed: bool) -> Ran[JobHow]:
        started = self._lan.lists_refresh(bool(from_feed))
        job = wait(self._client, started, LISTS_S, monotonic=self._monotonic)
        return job.ran if job.ran is not None else Ran[JobHow](end="timeout")

    def lists_state(self) -> ListsState:
        return self._lan.lists_state()

    def feed_put(self, name: FeedName, data: bytes) -> None:
        with tempfile.TemporaryFile(prefix="awg-bot-feed-") as f:
            f.write(data)
            f.flush()
            f.seek(0)
            self._lan.feed_put(name, Fd(f.fileno()))

    def lan_table(self) -> GwLanTable:
        return self._fw.gw_lan_table()

    def addrs(self) -> Sequence[LinkAddrs]:
        return tuple(self._iface.addrs_all())

    def upstreams(self) -> Sequence[Upstream]:
        return tuple(self._dns.upstreams())

    def resolver(self) -> UnitState:
        return self._unit.state(RESOLVER_UNIT)

    def plumbing(self) -> GwState:
        return self._link.gw_state()


__all__ = ["Core", "RESOLVER_UNIT"]
