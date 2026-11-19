"""_ctx.py — общий контекст сборки сеанса канала пары и гостевого канала: соседи из `build`, часы, сдвиг сроков,
настройки, чтение своей строки автомата `session`.

Контекст — данные без логики сеанса: части (`pairlink`, `inbound`, `liveness`, `endpoint`, `guestlink`) получают его
одним объектом и друг о друге знают только то, что им передала сборка.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.model import CHANNEL_PORT, PROBE_S, SUSPECT_S
from awgbot.agent.reserve.pair.api import PairHost, Pairing
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.api import Quorum
from awgbot.agent.reserve.session.api import Net, OwnAddr, Route, SessionHost, StParts
from awgbot.agent.reserve.session.model import SUSPECT_FLOOR_S, SessionData
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.peers.api import Api as PeersApi
from awgbot.agent.slots.api import Api as SlotsApi
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.reserve")

OWNER: Final = "reserve"                 # рамка записи сеанса (строка автомата и события адреса)


@dataclass(frozen=True)
class Ctx:
    engine: Engine
    kernel: Kernel
    store: PairStore
    compat: Compat
    keys: Keys
    pairing: Pairing
    pair_host: PairHost
    host: SessionHost
    parts: StParts
    own: OwnAddr
    routes: Mapping[str, Route]
    peers: PeersApi
    slots: SlotsApi
    zone: Zone
    quorum: Quorum
    settings: Conf
    events: Emitter
    net: Net
    clock: Clock
    mono: Callable[[], float]
    rnd: Callable[[], float]

    def wall(self) -> float:
        """Момент отправителя для поля `ts` конверта — часами ядра (справочно; в проверку не входит)."""
        return self.clock.now().timestamp()

    def jitter(self, base: float, frac: float) -> float:
        """`base` ± `frac` швом сдвига: строго периодическое слово в сети выглядит маячком."""
        return float(base) * (1.0 - frac + 2.0 * frac * self.rnd())

    def channel_port(self) -> Port:
        return Port(int(self.settings.get(CHANNEL_PORT)))

    def suspect_s(self) -> int:
        return max(int(self.settings.get(SUSPECT_S)), SUSPECT_FLOOR_S)

    def probe_s(self) -> int:
        return int(self.settings.get(PROBE_S))

    def own_data(self) -> SessionData:
        """Данные своей строки `session` (адрес второй стороны, отметки «сказано»): строки нет — начальные. В
        транзакции вызывающего — её соединением (движок читает соединением потока)."""
        for row in self.engine.rows():
            if row.machine == "session" and isinstance(row.data, SessionData):
                return row.data
        return SessionData()


__all__ = ["Ctx", "OWNER", "log"]
