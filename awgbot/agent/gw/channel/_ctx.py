"""_ctx.py — общий контекст частей модуля gw.channel: соседи, швы сборки и память процесса.

Память процесса (`Live`) — то, что живёт до конца процесса и в базу не идёт: открытая сессия, с какого момента,
линия второй стороны (`need`), отправленный снимок и его номер, последний снимок от монитора, счёт собственных байт
(с накладными на слово), ожидания ответа на переданную копию, побудка цикла подключения, «линк был жив на прошлом
такте», с какого момента нет конфига линка и погашен ли клиент, остановлены ли подключения (`hold`), просьба
переподключиться без паузы (`reconnect`), порт нынешней попытки и откуда он, моменты просьб о повторе доставок.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from awgbot.agent.gw.channel.api import ForeignServer, Part
from awgbot.agent.gw.channel.model import MSG_OVERHEAD, Delivery
from awgbot.agent.gw.channel.store import Store
from awgbot.agent.gw.channel.transport import Transport
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.gw.channel.session import Sess

Wait = Callable[[threading.Event, float], bool]


@dataclass
class Relayed:
    """Ожидание ответа сервера на одну передачу копии: `result` — тело `rst_done` (`None` — ответа нет: сессия
    кончилась или срок вышел); `sent` — все части записаны в сокет."""
    done: threading.Event = field(default_factory=threading.Event)
    sent: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Json] | None = None


@dataclass
class Live:
    lock: threading.Lock = field(default_factory=threading.Lock)
    snap_lock: threading.Lock = field(default_factory=threading.Lock)     # два снимка не идут вперемешку
    sess: "Sess | None" = None
    since: Moment | None = None
    need: str | None = None
    need_here: bool = False
    need_told: str = ""
    rx: int = 0
    tx: int = 0
    snap: dict[str, Json] | None = None          # последний снимок от монитора (тело без `rev`)
    snap_sent: dict[str, Json] | None = None     # отправленный в этой сессии
    rev: int = 0
    relays: dict[str, Relayed] = field(default_factory=dict)
    relay_busy: threading.Lock = field(default_factory=threading.Lock)
    kick: threading.Event = field(default_factory=threading.Event)       # будит паузу цикла подключения
    stopping: bool = False
    link_ok: bool | None = None
    gone_since: float | None = None
    retired: bool = False
    held: bool = False                           # подключения остановлены (`hold`)
    again: bool = False                          # переподключиться без паузы (`reconnect`)
    port: int | None = None                      # порт нынешней (последней) попытки
    port_env: bool = False                       # этот порт — из юнита обвязки, а не порт сессии части
    asked: dict[Delivery, float] = field(default_factory=dict)         # моменты просьб о повторе (unix)
    told: set[str] = field(default_factory=set)

    def account(self, rx: int = 0, tx: int = 0) -> None:
        """Одно слово канала (строка в одну сторону) — с накладными к обоим счётчикам."""
        with self.lock:
            self.rx += max(0, rx) + MSG_OVERHEAD
            self.tx += max(0, tx) + MSG_OVERHEAD

    def idle(self) -> bool:
        """Попыток подключения нет: клиент погашен или подключения остановлены."""
        return self.retired or self.held

    def redial(self) -> None:
        """Живую сессию — прочь, следующая попытка — без паузы. Канал без попыток (погашен, остановлен) так и
        остаётся: побудка его цикла видит `idle` и ждёт дальше."""
        with self.lock:
            self.again = True
            sess = self.sess
        if sess is not None:
            sess.close()
        self.kick.set()

    def tell_once(self, mark: str) -> bool:
        """Строка журнала с этой отметкой — первая за процесс."""
        with self.lock:
            if mark in self.told:
                return False
            self.told.add(mark)
            return True


@dataclass(frozen=True)
class Ctx:
    clock: Clock
    store: Store
    host: host_api.Api
    updates: updates_api.Api
    parts: Bind[tuple[Part, ...]]
    foreign: Bind[ForeignServer]
    transport: Transport
    monotonic: Callable[[], float]
    wait: Wait
    jitter: Callable[[float, float], float]
    live: Live

    def now(self) -> float:
        """Момент для `ts` конверта: часы ядра, секунды unix."""
        return self.clock.now().timestamp()


__all__ = ["Ctx", "Live", "Relayed", "Wait"]
