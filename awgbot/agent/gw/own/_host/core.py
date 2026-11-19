"""core.py — сторона хоста модуля gw.own над клиентом службы хоста."""
from __future__ import annotations

import logging
import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, HostRefused, wait
from awgbot.core.job.model import JobHow
from awgbot.core.lan import api as lan_api
from awgbot.core.lan.model import DOMAIN_S, FILL_S, Domain, DomainCmd, DomainEdit, ListsState, OwnFiles, OwnLists
from awgbot.core.model import Ran

log = logging.getLogger("awgbot.agent.gw.own")


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._lan: Final = host.of("lan", lan_api.Api)
        self._monotonic: Final = monotonic

    def edit(self, cmd: DomainCmd, domains: Sequence[str]) -> tuple[Ran[JobHow], DomainEdit | None]:
        started = self._lan.domain_edit(cmd, tuple(Domain(d) for d in domains))
        job = wait(self._client, started, DOMAIN_S, monotonic=self._monotonic)
        ran = job.ran if job.ran is not None else Ran[JobHow](end="timeout")
        if ran.end != "ok":
            return ran, None
        try:
            return ran, self._lan.domain_result(started.job)
        except HostRefused as e:
            # правка прошла, построчный итог не прочитан: исходы по доменам не выдумываются
            log.warning("свои списки: итог правки не прочитан: %s", e)
            return ran, None

    def items(self) -> OwnLists:
        return self._lan.domain_list()

    def sync(self, vpn: Sequence[str], ru: Sequence[str]) -> Ran[JobHow]:
        started = self._lan.domain_sync(tuple(Domain(d) for d in vpn), tuple(Domain(d) for d in ru))
        job = wait(self._client, started, DOMAIN_S, monotonic=self._monotonic)
        return job.ran if job.ran is not None else Ran[JobHow](end="timeout")

    def fill(self, domains: Sequence[str]) -> Ran[JobHow]:
        started = self._lan.domain_fill(tuple(Domain(d) for d in domains))
        job = wait(self._client, started, FILL_S, monotonic=self._monotonic)
        return job.ran if job.ran is not None else Ran[JobHow](end="timeout")

    def files(self) -> OwnFiles:
        return self._lan.domain_print()

    def counts(self) -> ListsState:
        return self._lan.lists_state()


__all__ = ["Core"]
