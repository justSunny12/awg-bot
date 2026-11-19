"""_ctx.py — общий контекст сборки сеанса канала пары и гостевого канала: соседи из `build`, часы, сдвиг сроков,
настройки, чтение своей строки автомата `session` и шов цели сессии сопряжения.

Контекст — данные без логики сеанса: части (`pairlink`, `inbound`, `liveness`, `endpoint`, `guestlink`) получают его
одним объектом и друг о друге знают только то, что им передала сборка.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Final, Mapping, Protocol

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
from awgbot.agent.reserve.session.api import Net, Route, SessionHost, StParts
from awgbot.agent.reserve.session.model import LIVENESS_TICK_S, SessionData
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.peers.api import Api as PeersApi
from awgbot.agent.slots.api import Api as SlotsApi
from awgbot.agent.wire.pair.words import PairHello
from awgbot.proto.types import Addr4, Port

log = logging.getLogger("awgbot.agent.reserve")

OWNER: Final = "reserve"                 # рамка записи сеанса (строка автомата и события адреса)
# планка порога подозрения: верхний край keepalive линка пары («25-35») плюс такт — тишина короче бывает и у живого
# линка; настройка ниже планки не исполняется
KEEPALIVE_MAX_S: Final = 35
SUSPECT_FLOOR_S: Final = KEEPALIVE_MAX_S + LIVENESS_TICK_S


@dataclass(frozen=True)
class PairTarget:
    """Куда и каким ключом говорить сессии сопряжения: адрес пригласившего в /30 линка приглашения, порт канала, ключ
    подписи. Секрет (`key`) — не в журнал."""
    addr: Addr4
    port: Port
    key: bytes


class PairingLink(Protocol):
    """Шов сессии сопряжения: у договора соседей нет ни адреса и ключа канала приглашения (строки пары ещё нет), ни
    первого слова принявшего (`pair_hello` собирает память сопряжения). Нет шва — сессии сопряжения не ведутся."""

    def target(self) -> PairTarget | None: ...

    def hello(self) -> PairHello | None: ...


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
    pairing_link: PairingLink | None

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


def gate(fn: Callable[[], object], what: str) -> bool:
    """Вызов соседа, чей отказ сеанс не рвёт: строка журнала, `False`."""
    try:
        fn()
        return True
    except Exception as e:                                # noqa: BLE001 — отказ соседа сеанс не рвёт
        log.warning("канал пары: %s не прошло: %s", what, e)
        return False


__all__ = ["Ctx", "KEEPALIVE_MAX_S", "OWNER", "PairTarget", "PairingLink", "SUSPECT_FLOOR_S", "gate", "log"]
