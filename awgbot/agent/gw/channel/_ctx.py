"""_ctx.py — общий контекст частей модуля gw.channel: соседи, швы сборки и память процесса.

Память процесса (`Live`) — то, что живёт до конца процесса и в базу не идёт: открытая сессия, с какого момента,
линия второй стороны (`need`), отправленный снимок и его номер, последний снимок от монитора, счёт собственных байт
(с накладными на слово), идущая передача копии (она же — занятость «одна передача за раз»), побудка цикла подключения,
проба жизни сервера (когда сервер говорил последним, порог тишины этой пробы, когда ушла проба — по монотонным
часам), с какого момента нет конфига линка и погашен ли клиент, остановлены ли подключения (`hold`), просьба
переподключиться без паузы (`reconnect`), порт нынешней попытки и откуда он, порт канала из выжимки обхода
`gw.host`, при котором юнит последний раз перечитан сторожем, и порт из того чтения, моменты просьб о повторе доставок.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Final

from awgbot.agent.gw.channel.needs import Part
from awgbot.agent.gw.channel.model import MSG_OVERHEAD, Delivery
from awgbot.agent.gw.channel.store import Store
from awgbot.agent.gw.channel.transport import Transport
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.gw.channel.session import Sess

Wait = Callable[[threading.Event, float], bool]

# такт `watch`: его будят сборка (коммит `gw.host`) и части, после которых проба должна пересчитать свой шаг
WATCH_JOB: Final = "gw.channel.watch"


@dataclass
class Relayed:
    """Одна принятая передача копии в памяти процесса: `tid` — номер передачи (`id` частей), `since` — момент
    приёма, `sess` — сессия, в очередь которой встали части. Событий два, оба отдаются очереди отправки сессии:
    `done` — «дальше незачем» (ответ сервера, конец сессии или сказанный исход: оставшиеся части не идут); `wake` —
    его ставит сессия, когда все части записаны в сокет, и `end` — вместе с `done`: такт ждёт «всё ушло» или «конец»
    одним ожиданием. Ушло ли всё, `end` запоминает в `went` до своей побудки (`None` — передача не кончена);
    `result` — тело `rst_done` (`None` — ответа нет). Меняется под замком `Live`."""
    tid: str
    since: Moment
    sess: "Sess"
    done: threading.Event = field(default_factory=threading.Event)
    wake: threading.Event = field(default_factory=threading.Event)
    went: bool | None = None
    result: dict[str, Json] | None = None

    def end(self, result: dict[str, Json] | None = None) -> None:
        """Передача кончена: первый конец запоминает ответ и то, ушли ли все части (их побудку ставила только
        сессия), прочие — ничего не меняют."""
        if self.went is None:
            self.went = self.wake.is_set()
            self.result = result
        self.done.set()
        self.wake.set()

    def all_went(self) -> bool:
        return self.went if self.went is not None else self.wake.is_set()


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
    relay: Relayed | None = None                 # идущая передача копии: есть — вторая получает busy{why: relay}
    kick: threading.Event = field(default_factory=threading.Event)       # будит паузу цикла подключения
    stopping: bool = False
    heard: float | None = None                   # последнее принятое слово сервера в сессии (и её открытие)
    quiet: float | None = None                   # порог тишины нынешней пробы со сдвигом; `None` — ещё не вытянут
    pinged: float | None = None                  # проба ушла и ждёт слова сервера
    gone_since: float | None = None
    retired: bool = False
    held: bool = False                           # подключения остановлены (`hold`)
    again: bool = False                          # переподключиться без паузы (`reconnect`)
    port: int | None = None                      # порт нынешней (последней) попытки
    port_env: bool = False                       # этот порт — из юнита обвязки, а не порт сессии части
    # выжимка обхода (прочитаны ли строки юнита, порт) при последнем живом чтении юнита сторожем и порт, который
    # дало то чтение; пишет только сторож; `None` — не читал
    seen_port: tuple[tuple[bool, int | None], int] | None = None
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
    events: Emitter
    timer: Timer
    host: host_api.Api
    updates: updates_api.Api
    parts: Bind[tuple[Part, ...]]
    transport: Transport
    monotonic: Callable[[], float]
    wait: Wait
    jitter: Callable[[float, float], float]
    live: Live

    def now(self) -> float:
        """Момент для `ts` конверта: часы ядра, секунды unix."""
        return self.clock.now().timestamp()


__all__ = ["Ctx", "Live", "Relayed", "WATCH_JOB", "Wait"]
