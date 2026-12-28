"""core.py — сторона хоста модуля gw.host над клиентом службы хоста."""
from __future__ import annotations

import time
from typing import Callable, Final

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import Forward, GwTable
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import Handshake, Params, PeerSeen, PeerState
from awgbot.core.job.model import JobHow
from awgbot.core.link import api as link_api
from awgbot.core.link.model import (Conf, ConfKind, GwApplyHow, GwEnv, GwEnvKey, GwEnvPut, GwJoinHow, GwLinkHow,
                                    GwState, GwUplinkBeginHow, GwUplinkEndHow, UplinkKeys)
from awgbot.core.model import Ran
from awgbot.core.route import api as route_api
from awgbot.core.route.model import DefaultRoute, GwPolicy
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import UnitState
from awgbot.proto.types import IfAddr4, IfName, Moment, Net4, Port, WgKey

UNIT: Final = "awg-link-gw.service"          # юнит обвязки шлюза


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._link: Final = host.of("link", link_api.Api)
        self._fw: Final = host.of("fw", fw_api.Api)
        self._route: Final = host.of("route", route_api.Api)
        self._iface: Final = host.of("iface", iface_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)
        self._monotonic: Final = monotonic

    # ── обвязка ─────────────────────────────────────────────────────────────
    def gw_state(self) -> GwState:
        return self._link.gw_state()

    def gw_env(self) -> GwEnv:
        return self._link.gw_env()

    def gw_env_put(self, patch: GwEnv, drop: tuple[GwEnvKey, ...]) -> GwEnvPut:
        return self._link.gw_env_put(patch, drop)

    def gw_issued(self) -> Moment | None:
        return self._link.gw_issued()

    def gw_issued_put(self, at: Moment) -> bool:
        return bool(self._link.gw_issued_put(at))

    def unit_state(self) -> UnitState:
        return self._unit.state(UNIT)

    def gw_reassert(self) -> Ran[GwApplyHow]:
        return self._link.gw_reassert()

    # ── линк, аплинк, сопряжение ────────────────────────────────────────────
    def gw_link_get(self, kind: ConfKind) -> Conf | None:
        return self._link.gw_link_get(kind)

    def gw_link_apply(self, conf: Conf, iface_nets: tuple[Net4, ...], extra: GwEnv | None) -> Ran[GwLinkHow]:
        return self._link.gw_link_apply(conf, iface_nets, extra)

    def gw_uplink_begin(self, conf: Conf, uplink_if: str, keys: UplinkKeys, wait: int) -> Ran[GwUplinkBeginHow]:
        return self._link.gw_uplink_begin(conf, IfName(uplink_if), keys, wait)

    def gw_uplink_end(self, uplink_if: str, commit: bool, restore: UplinkKeys | None) -> Ran[GwUplinkEndHow]:
        return self._link.gw_uplink_end(IfName(uplink_if), commit, restore)

    def gw_join(self, conf: Conf, channel_port: Port | None) -> Ran[GwJoinHow]:
        return self._link.gw_join(conf, channel_port)

    def gw_join_finish(self, channel_port: Port | None, extra: GwEnv, limit_s: int) -> Ran[JobHow]:
        started = self._link.gw_join_finish(channel_port, extra)
        return wait(self._client, started, limit_s, monotonic=self._monotonic)

    # ── таблица, маршруты ───────────────────────────────────────────────────
    def gw_table(self) -> GwTable:
        return self._fw.gw_table()

    def gw_forward(self) -> Forward:
        return self._fw.gw_forward()

    def default_route(self) -> DefaultRoute:
        return self._route.default_route()

    def link_routes(self, dev: str) -> tuple[Net4, ...]:
        return tuple(self._route.link_routes(IfName(dev)))

    def link_routes6(self, dev: str) -> tuple[str, ...]:
        return tuple(str(n) for n in self._route.link_routes6(IfName(dev)))

    def gw_policy(self, table: int, mark: int, uplink: str) -> GwPolicy:
        return self._route.gw_policy(table, mark, IfName(uplink))

    def gw_policy_put(self, table: int, mark: int, uplink: str) -> GwPolicy:
        return self._route.gw_policy_put(table, mark, IfName(uplink))

    # ── интерфейсы ──────────────────────────────────────────────────────────
    def names(self) -> tuple[IfName, ...]:
        return tuple(self._iface.names())

    def show(self, iface: str) -> tuple[PeerState, ...]:
        return tuple(self._iface.show(IfName(iface)))

    def handshake(self, iface: str) -> Handshake:
        return self._iface.handshake(IfName(iface))

    def handshakes(self) -> tuple[PeerSeen, ...]:
        return tuple(self._iface.handshakes())

    def params(self, iface: str) -> Params:
        return self._iface.params(IfName(iface))

    def live_addrs(self, iface: str) -> tuple[IfAddr4, ...]:
        return tuple(self._iface.live_addrs(IfName(iface)))

    def restart(self, iface: str) -> None:
        self._iface.restart(IfName(iface))

    def peer_endpoint_live(self, iface: str, pub: str, endpoint: str) -> None:
        self._iface.peer_endpoint_live(IfName(iface), WgKey(pub), endpoint)

    def rebind(self, iface: str) -> bool:
        return self._iface.rebind(IfName(iface))


__all__ = ["Core", "UNIT"]
