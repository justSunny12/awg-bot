"""core.py — сторона хоста модуля routing над клиентом службы хоста."""
from __future__ import annotations

import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.core.fw import api as fw_api
from awgbot.core.job import api as job_api
from awgbot.core.job.model import Started
from awgbot.core.fw.model import AcctImage
from awgbot.core.route import api as route_api
from awgbot.core.route.model import (PROVISION_S, DomainList, Facts, HostParams, PolicyResult, PolicyState, Probe,
                                     ProbeTarget, Provisioned, Rule, State)
from awgbot.proto.types import Addr4, IfName, Net4


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._route: Final = host.of("route", route_api.Api)
        self._fw: Final = host.of("fw", fw_api.Api)
        self._monotonic: Final = monotonic

    def dst_ensure(self, name: str) -> bool:
        return bool(self._route.dst_ensure(name))

    def src_put(self, name: str, addrs: Sequence[str]) -> bool:
        return bool(self._route.src_put(name, tuple(Addr4(a) for a in addrs)))

    def set_del(self, name: str) -> bool:
        return bool(self._route.set_del(name))

    def rules_put(self, rules: Sequence[Rule], mark: int) -> bool:
        return bool(self._route.rules_put(tuple(rules), int(mark)))

    def hooks_put(self, subnets: Sequence[str]) -> bool:
        return bool(self._route.hooks_put(tuple(Net4(s) for s in subnets)))

    def clamp_add(self, link: str) -> bool:
        return bool(self._route.clamp_add(IfName(link)))

    def domains_put(self, lists: Sequence[DomainList]) -> bool:
        return bool(self._route.domains_put(tuple(lists)))

    def state(self) -> State:
        return self._route.state()

    def members(self, names: Sequence[str]) -> dict[str, frozenset[str]]:
        if not names:
            return {}
        return {str(m.name): frozenset(str(a) for a in m.addrs) for m in self._route.members(tuple(names))}

    def sizes(self, names: Sequence[str]) -> dict[str, int]:
        if not names:
            return {}
        return {str(s.name): int(s.count) for s in self._route.sizes(tuple(names))}

    def rule_put(self, table: int, mark: int) -> PolicyResult:
        return self._route.rule_put(int(table), int(mark))

    def active_put(self, table: int, link: str | None) -> PolicyResult:
        return self._route.active_put(int(table), None if link is None else IfName(link))

    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> PolicyResult:
        return self._route.slot_put(int(table), int(slot), IfName(link), None if via is None else Addr4(via))

    def slot_drop(self, table: int, slot: int) -> PolicyResult:
        return self._route.slot_drop(int(table), int(slot))

    def policy_state(self) -> PolicyState:
        return self._route.policy_state()

    def probe(self, targets: Sequence[ProbeTarget], timeout: int, mark: int) -> Probe:
        return self._route.probe(tuple(targets), int(timeout), int(mark))

    def facts(self, link: str | None, subnets: Sequence[str]) -> Facts:
        return self._route.facts(None if link is None else IfName(link), tuple(Net4(s) for s in subnets))

    def acct(self) -> AcctImage | None:
        return self._fw.acct_get()

    def host_put(self, params: HostParams) -> bool:
        return bool(self._route.host_put(params))

    def provision_start(self, keepalive: str) -> str:
        return str(self._route.provision(keepalive).job)

    def provision_wait(self, job: str) -> Provisioned:
        wait(self._client, Started(job=job), PROVISION_S, monotonic=self._monotonic)
        return self._route.provision_result(job)

    def provisioning(self) -> bool:
        return any(j.kind == "routeprov" for j in self._client.of("job", job_api.Api).running())


__all__ = ["Core"]
