"""core.py — сторона хоста модуля peers над клиентом службы хоста."""
from __future__ import annotations

import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import (DEFINE_S, ConfChange, ConfHead, ConfPeer, Defined, IfaceImage, Params, Peer,
                                     PeerState)
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import UnitState
from awgbot.proto.types import IfAddr4, IfName, Net4, Port, WgKey


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._iface: Final = host.of("iface", iface_api.Api)
        self._wait: Final = host.waiting("iface", iface_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)
        self._monotonic: Final = monotonic

    def show(self, iface: str) -> Sequence[PeerState]:
        return self._iface.show(IfName(iface))

    def params(self, iface: str) -> Params:
        return self._iface.params(IfName(iface))

    def psk(self) -> str:
        return str(self._iface.psk())

    def conf_peers(self, iface: str) -> Sequence[ConfPeer]:
        return self._iface.conf_peers(IfName(iface))

    def allowed(self, iface: str) -> Sequence[str]:
        return self._iface.allowed(IfName(iface))

    def addrs(self, iface: str) -> Sequence[str]:
        return self._iface.addrs(IfName(iface))

    def heads(self) -> Sequence[ConfHead]:
        return self._iface.heads()

    def live_addrs(self, iface: str) -> Sequence[str]:
        return self._iface.live_addrs(IfName(iface))

    def conf_wait(self, iface: str, seen: str | None, seconds: int) -> ConfChange:
        return self._wait.conf_wait(IfName(iface), seen, seconds)

    def image(self, iface: str) -> IfaceImage:
        return self._iface.image(IfName(iface))

    def addr_put(self, iface: str, cidr: str) -> bool:
        return bool(self._iface.addr_put(IfName(iface), IfAddr4(cidr)))

    def addr_del(self, iface: str, cidr: str) -> bool:
        return bool(self._iface.addr_del(IfName(iface), IfAddr4(cidr)))

    def peer_put(self, iface: str, peer: Peer) -> bool:
        return bool(self._iface.peer_put(IfName(iface), peer))

    def rebuild(self, iface: str, back: Sequence[Peer]) -> bool:
        return bool(self._iface.rebuild(IfName(iface), tuple(back)))

    def peer_allowed_live(self, iface: str, pub: str, allowed: Sequence[str]) -> None:
        self._iface.peer_allowed_live(IfName(iface), WgKey(pub), tuple(Net4(n) for n in allowed))

    def peer_del(self, iface: str, pub: str) -> bool:
        return bool(self._iface.peer_del(IfName(iface), WgKey(pub)))

    def restart(self, iface: str) -> None:
        self._iface.restart(IfName(iface))

    def define(self, iface: str, subnet_prefix: str, port: int | None) -> tuple[Ran[JobHow], Defined | None]:
        started = self._iface.define(IfName(iface), subnet_prefix, None if port is None else Port(port))
        job = wait(self._client, started, DEFINE_S, monotonic=self._monotonic)
        ran = job.ran
        if ran is None:                           # `wait` отдаёт только законченное задание
            return Ran[JobHow](end="timeout"), None
        if ran.end != "ok":
            return ran, None
        return ran, self._iface.define_result(started.job)

    def retire(self, iface: str) -> bool:
        return bool(self._iface.retire(IfName(iface)))

    def iface_state(self, iface: str) -> UnitState:
        return self._unit.iface_state(IfName(iface))


__all__ = ["Core"]
