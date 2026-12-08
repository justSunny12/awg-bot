"""core.py — сторона хоста модуля slots над клиентом службы хоста."""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.agent.kernel.host import HostClient
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import ConfStage
from awgbot.core.link import api as link_api
from awgbot.core.link.model import (I1, PING_COUNT, Conf, JoinId, SlotJoinHow, SlotJoinStep, SlotLink, SlotPutHow,
                                    SlotPutStep, SlotRekeyHow, SlotRekeyStep, SlotResetHow, SlotRollbackHow)
from awgbot.core.model import Ran
from awgbot.core.route import api as route_api
from awgbot.core.route.model import LanEntry, LanPrefix
from awgbot.core.update import api as update_api
from awgbot.proto.types import IfName, Net4


class Core:
    def __init__(self, host: HostClient) -> None:
        self._link: Final = host.of("link", link_api.Api)
        self._iface: Final = host.of("iface", iface_api.Api)
        self._route: Final = host.of("route", route_api.Api)
        self._update: Final = host.of("update", update_api.Api)

    def slot_put(self, link: SlotLink, step: SlotPutStep) -> Ran[SlotPutHow]:
        return self._link.slot_put(link, step)

    def slot_join(self, link: SlotLink, step: SlotJoinStep, join: JoinId | None = None,
                  replace: bool = False) -> Ran[SlotJoinHow]:
        return self._link.slot_join(link, step, join, replace)

    def slot_rekey(self, link: SlotLink, step: SlotRekeyStep, i1: I1 | None = None) -> Ran[SlotRekeyHow]:
        return self._link.slot_rekey(link, step, i1)

    def slot_reset(self, link: SlotLink) -> Ran[SlotResetHow]:
        return self._link.slot_reset(link)

    def slot_rollback(self, link: SlotLink) -> Ran[SlotRollbackHow]:
        return self._link.slot_rollback(link)

    def slot_side(self, iface: str, stage: ConfStage = "live") -> Conf:
        return self._link.slot_side(IfName(iface), stage)

    def link_pub(self, iface: str) -> str:
        return str(self._iface.params(IfName(iface)).pub)

    def slot_ping(self, iface: str) -> int | None:
        return self._link.slot_ping(IfName(iface), count=PING_COUNT).ms

    def lanmap_put(self, entries: Sequence[LanEntry], space: Net4, prefixes: Sequence[LanPrefix]) -> bool:
        return bool(self._route.lanmap_put(tuple(entries), space, tuple(prefixes)))

    def lanmap_present(self) -> bool:
        return bool(self._route.lanmap_present())

    def installing(self) -> bool:
        return bool(self._update.state().busy)


__all__ = ["Core"]
