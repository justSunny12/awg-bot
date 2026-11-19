"""_ctx.py — общее для частей gw.reserve: хранилище, сторона хоста, сеть, соседи, часы, источник случайности сроков,
и перечень частей (части зовут друг друга через него: слово `state` резерва меняет и пересылку, и эпоху голосующего).

Части создаёт исполнитель (`ops.Reserve`) и ставит в `Parts` по одной строке; до старта тактов и задач все места
заполнены. Части памяти процесса держат сами; общая запись — ключи `st_gw_reserve` через `Store`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.reserve._host import Host
from awgbot.agent.gw.reserve._net import Net
from awgbot.agent.gw.reserve.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.quorum.api import Spread
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.gw.reserve.guest.client import Guest
    from awgbot.agent.gw.reserve.link.forward import Forward
    from awgbot.agent.gw.reserve.link.section import SectionPart
    from awgbot.agent.gw.reserve.record import Record
    from awgbot.agent.gw.reserve.srvaddr import SrvAddr
    from awgbot.agent.gw.reserve.tgvia import TgVia
    from awgbot.agent.gw.reserve.voter.doc import Doc
    from awgbot.agent.gw.reserve.voter.part import Voters
    from awgbot.agent.gw.reserve.voter.socks import Socks
    from awgbot.agent.gw.reserve.watch import Watch

log = logging.getLogger("awgbot.agent.gw.reserve")


@dataclass(frozen=True)
class Ctx:
    store: Store
    host: Host
    net: Net
    gwhost: gwhost_api.Api
    channel: channel_api.Api
    telegram: telegram_api.Api
    events: Emitter
    clock: Clock
    conf: Conf
    mono: Callable[[], float]
    spread: Spread

    def jitter(self, base: float, frac: float = 0.4) -> float:
        """base ± frac: сетевые сроки — не строго периодически."""
        return float(base) * self.spread(1.0 - frac, 1.0 + frac)

    def moment(self) -> Moment:
        return self.clock.moment()

    def now(self) -> datetime:
        return self.clock.now()

    def wall(self) -> float:
        """Секунды unix по часам ядра (поле `ts` конверта)."""
        return self.clock.now().timestamp()

    def age(self, moment: str) -> float | None:
        """Секунд с момента хранения по часам ядра; не разобрать — `None`."""
        try:
            return (self.clock.now() - self.clock.parse(moment)).total_seconds()
        except (TypeError, ValueError):
            return None


class Parts:
    """Части исполнителя: заполняются сборкой исполнителя до старта."""

    section: "SectionPart"
    forward: "Forward"
    watch: "Watch"
    guest: "Guest"
    voters: "Voters"
    doc: "Doc"
    socks: "Socks"
    tgvia: "TgVia"
    srvaddr: "SrvAddr"
    record: "Record"


__all__ = ["Ctx", "Parts", "log"]
