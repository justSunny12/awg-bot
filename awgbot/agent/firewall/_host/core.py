"""core.py — сторона хоста модуля firewall над клиентом службы хоста."""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.agent.kernel.host import HostClient
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import HostPut, HostSet, HostSpec, HostState, Relay, SetLive
from awgbot.core.host import api as host_api
from awgbot.core.host.model import Rivals
from awgbot.core.route import api as route_api


class Core:
    def __init__(self, host: HostClient) -> None:
        self._fw: Final = host.of("fw", fw_api.Api)
        self._route: Final = host.of("route", route_api.Api)
        self._host: Final = host.of("host", host_api.Api)

    def put(self, spec: HostSpec) -> HostPut:
        return self._fw.host_put(spec)

    def try_(self, spec: HostSpec, seconds: int) -> None:
        self._fw.host_try(spec, int(seconds))

    def try_end(self) -> bool:
        return bool(self._fw.host_try_end())

    def state(self) -> HostState:
        return self._fw.host_state()

    def set_live(self, name: HostSet) -> SetLive:
        return self._fw.host_set(name)

    def accepted(self) -> HostSpec | None:
        return self._fw.host_accepted()

    def render(self, spec: HostSpec) -> str:
        return str(self._fw.host_render(spec))

    def relay(self) -> Relay:
        return self._fw.host_relay()

    def default_devs(self) -> Sequence[str]:
        return tuple(str(d) for d in self._route.default_devs())

    def rivals(self) -> Rivals:
        return self._host.fw_rivals()


__all__ = ["Core"]
