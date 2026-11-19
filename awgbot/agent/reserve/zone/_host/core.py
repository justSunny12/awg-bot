"""core.py — сторона хоста подпакета zone над клиентом службы хоста."""
from __future__ import annotations

import os
import tempfile
import time
from typing import Callable, Final, TypeVar

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.agent.reserve.zone.model import ZoneRefused
from awgbot.core.iface.model import PeerState
from awgbot.core.link.model import Conf
from awgbot.core.model import Ran
from awgbot.core.zone import api as zone_api
from awgbot.core.zone.model import (TOOLS_S, GuestFile, GuestRead, GuestSizes, Plan, Relay, Tool, ZoneLive, ZoneNets,
                                    ZoneState)
from awgbot.proto.types import Fd, IfName, Port

H = TypeVar("H")


def warns(ran: Ran[H]) -> tuple[str, ...]:
    """Исход исполнителя: прошло — коды предупреждений; отказ скрипта или снятие по сроку — `ZoneRefused`."""
    if ran.end == "ok":
        return tuple(str(w) for w in ran.warns)
    if ran.end == "timeout":
        raise ZoneRefused("timeout", "", ran.text)
    raise ZoneRefused("refused", str(ran.why or ""), ran.text)


class Core:
    """`zone.api.ZoneHost` над клиентом службы хоста. `monotonic` — часы срока ожидания задания пакетов."""

    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._zone: Final = host.of("zone", zone_api.Api)
        self._monotonic: Final = monotonic

    # ── чтения ───────────────────────────────────────────────────────────────
    def plan(self, nets: ZoneNets) -> Plan:
        return self._zone.plan(nets)

    def state(self) -> ZoneState:
        return self._zone.state()

    def live(self, nets: ZoneNets) -> ZoneLive:
        return self._zone.live(nets)

    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]:
        return tuple(self._zone.iface_show(iface))

    def guest_sizes(self) -> GuestSizes:
        return self._zone.guest_sizes()

    def guest_get(self, name: GuestRead) -> bytes:
        fd = int(self._zone.guest_get(name))
        with os.fdopen(fd, "rb") as f:                   # дескриптор — на копию службы хоста, закрываем сами
            return f.read()

    # ── файлы и юнит гостя ───────────────────────────────────────────────────
    def guest_put(self, name: GuestFile, data: bytes) -> None:
        with tempfile.TemporaryFile(prefix="awg-bot-guest-") as f:
            f.write(data)
            f.flush()
            f.seek(0)
            self._zone.guest_put(name, Fd(f.fileno()))

    def guest_start(self) -> None:
        self._zone.guest_start()

    def guest_stop(self) -> None:
        self._zone.guest_stop()

    def guest_active(self) -> bool:
        return bool(self._zone.guest_active())

    def guest_mem(self, nets: ZoneNets, memory_mb: int) -> tuple[str, ...]:
        return warns(self._zone.guest_mem(nets, memory_mb))

    # ── стороны линков ───────────────────────────────────────────────────────
    def link_put(self, iface: IfName, conf: Conf) -> bool:
        return bool(self._zone.link_put(iface, conf))

    def link_del(self, iface: IfName) -> bool:
        return bool(self._zone.link_del(iface))

    # ── действия над зоной ───────────────────────────────────────────────────
    def shell(self, nets: ZoneNets, channel_port: Port) -> tuple[str, ...]:
        return warns(self._zone.shell(nets, channel_port))

    def store_mount(self, nets: ZoneNets, size_mb: int) -> tuple[str, ...]:
        return warns(self._zone.store_mount(nets, size_mb))

    def serve(self, nets: ZoneNets, webhook_port: Port | None) -> tuple[str, ...]:
        return warns(self._zone.serve(nets, webhook_port))

    def relay(self, nets: ZoneNets, to: Relay) -> tuple[str, ...]:
        return warns(self._zone.relay(nets, to))

    def relay_flush(self, nets: ZoneNets) -> tuple[str, ...]:
        return warns(self._zone.relay_flush(nets))

    def teardown(self, nets: ZoneNets) -> tuple[str, ...]:
        return warns(self._zone.teardown(nets))

    def wipe(self, nets: ZoneNets) -> tuple[str, ...]:
        return warns(self._zone.wipe(nets))

    def install_tools(self, names: tuple[Tool, ...]) -> tuple[str, ...]:
        job = wait(self._client, self._zone.install_tools(names), TOOLS_S, monotonic=self._monotonic)
        if job.ran is None:                              # `wait` отдаёт только кончившееся задание
            raise ZoneRefused("timeout")
        return warns(job.ran)


__all__ = ["Core", "warns"]
