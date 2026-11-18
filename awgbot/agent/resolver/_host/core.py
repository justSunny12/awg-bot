"""core.py — сторона хоста модуля resolver над клиентом службы хоста."""
from __future__ import annotations

import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, HostRefusal, HostRefused, wait
from awgbot.core.dns import api as dns_api
from awgbot.core.dns.model import USERS_DNS_S, AdminDns, AdminHow, SmbService, UsersDns
from awgbot.core.job.model import JobHow, Started
from awgbot.core.model import Ran
from awgbot.proto.types import Addr4, Net4


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._dns: Final = host.of("dns", dns_api.Api)
        self._monotonic: Final = monotonic

    def _done(self, started: Started) -> Ran[JobHow]:
        job = wait(self._client, started, USERS_DNS_S, monotonic=self._monotonic)
        if job.ran is None:                       # `wait` отдаёт только законченное задание
            raise HostRefused(HostRefusal(op="job.wait", code="timeout", why="job"))
        return job.ran

    def users_state(self) -> UsersDns:
        return self._dns.users_state()

    def users_install(self, addr: str) -> Ran[JobHow]:
        return self._done(self._dns.users_install(Addr4(addr)))

    def users_listen_add(self, addr: str) -> Ran[JobHow]:
        return self._done(self._dns.users_listen_add(Addr4(addr)))

    def users_listen_drop(self, addr: str) -> Ran[JobHow]:
        return self._done(self._dns.users_listen_drop(Addr4(addr)))

    def users_dropin(self) -> Ran[JobHow]:
        return self._done(self._dns.users_dropin())

    def admin_state(self) -> AdminDns:
        return self._dns.admin_state()

    def admin_ensure(self, upstream: str, addr: str) -> Ran[AdminHow]:
        return self._dns.admin_ensure(Addr4(upstream), Addr4(addr))

    def records_put(self, services: Sequence[SmbService], nets: Sequence[str], digest: str) -> bool:
        return bool(self._dns.records_put(tuple(services), tuple(Net4(n) for n in nets), digest))

    def intercept_apply(self) -> Ran[AdminHow]:
        return self._dns.intercept_apply()


__all__ = ["Core"]
