"""ops.py — исполнение команд модуля link: на этапе 2 — сторона шлюза."""
from __future__ import annotations

from typing import Final

from awgbot.core.link.gw import GwLink
from awgbot.core.job.model import Started
from awgbot.core.link.model import Conf, EnvLine, RsvMode, Script, Transfer
from awgbot.core.unit.model import UnitEnvLine
from awgbot.proto.types import Addr4, IfName, Net4, Port


class Link:
    def __init__(self, gw: GwLink) -> None:
        self._gw: Final = gw

    def gw_link_apply(self, conf: Conf, iface_nets: tuple[Net4, ...], extra: tuple[EnvLine, ...]) -> Script:
        return self._gw.link_apply(conf, tuple(str(n) for n in iface_nets), extra)

    def gw_uplink_begin(self, conf: Conf, uplink_if: IfName, keys: tuple[UnitEnvLine, ...], wait: int) -> Script:
        return self._gw.uplink_begin(conf, str(uplink_if), keys, wait)

    def gw_uplink_end(self, uplink_if: IfName, commit: bool, restore: tuple[UnitEnvLine, ...] = ()) -> Script:
        return self._gw.uplink_end(str(uplink_if), commit, restore)

    def gw_join(self, conf: Conf, channel_port: Port | None) -> Script:
        return self._gw.join(conf, int(channel_port) if channel_port else None)

    def gw_join_finish(self, channel_port: Port | None, env: tuple[EnvLine, ...]) -> Started:
        return self._gw.join_finish(int(channel_port) if channel_port else None, env)

    def gw_rsv_up(self, conf: Conf, admin_ips: tuple[Addr4, ...]) -> Script:
        return self._gw.rsv_up(conf, tuple(str(a) for a in admin_ips))

    def gw_rsv(self, mode: RsvMode, arg: str) -> Script:
        return self._gw.rsv(mode, arg)

    def gw_rsv_transfer(self) -> Transfer:
        return self._gw.rsv_transfer()
