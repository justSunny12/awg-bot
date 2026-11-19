"""core.py — сторона хоста модуля gw.sshaccess над клиентом службы хоста."""
from __future__ import annotations

import logging
import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, HostRefused, wait
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import GwDynSet, GwLocal, NetAny
from awgbot.core.host import api as host_api
from awgbot.core.host.model import PORT_PUT_S, PortHolder, PortPut, Rivals, SshdOwner
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran
from awgbot.core.route import api as route_api
from awgbot.proto.types import IfName, Port

log = logging.getLogger("awgbot.agent.gw.sshaccess")


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._host: Final = host.of("host", host_api.Api)
        self._fw: Final = host.of("fw", fw_api.Api)
        self._route: Final = host.of("route", route_api.Api)
        self._monotonic: Final = monotonic

    def listening(self) -> Sequence[int]:
        return tuple(sorted({int(p) for p in self._host.sshd_listening()}))

    def owner(self) -> SshdOwner:
        return self._host.sshd_owner()

    def omv_rules(self) -> int:
        return int(self._host.omv_firewall_rules())

    def port_busy(self, port: int) -> PortHolder | None:
        return self._host.port_busy(Port(int(port)))

    def port_put(self, port: int) -> tuple[Ran[JobHow], PortPut | None]:
        started = self._host.sshd_port_put(Port(int(port)))
        job = wait(self._client, started, PORT_PUT_S, monotonic=self._monotonic)
        ran = job.ran if job.ran is not None else Ran[JobHow](end="timeout")
        if ran.end == "ok":
            return ran, None
        try:
            return ran, self._host.port_put_result(started.job)
        except HostRefused as e:
            # итог задания уже есть: без его данных отказ всё равно назовёт причину кодом
            log.warning("sshd шлюза: данные итога смены порта не прочитаны: %s", e)
            return ran, None

    def rivals(self) -> Rivals:
        return self._host.fw_rivals()

    def local(self) -> GwLocal:
        return self._fw.gw_local()

    def local_put(self, patch: GwLocal) -> bool:
        return bool(self._fw.gw_local_put(patch))

    def set_put(self, name: GwDynSet, elems: Sequence[str]) -> bool:
        return bool(self._fw.gw_set_put(name, tuple(NetAny(str(e)) for e in elems)))

    def default_dev(self) -> str | None:
        got = self._route.default_route()
        return str(got.dev) if got.present and got.dev else None

    def link_routes(self, dev: str) -> Sequence[str]:
        return tuple(str(n) for n in self._route.link_routes(IfName(dev)))

    def link_routes6(self, dev: str) -> Sequence[str]:
        return tuple(str(n) for n in self._route.link_routes6(IfName(dev)))


__all__ = ["Core"]
