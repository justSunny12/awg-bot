"""_core.py — общее исполнителя модуля routing: соседи, память процесса, замки, настройки.

Память процесса (`Memory`) в базу не пишется: окно замеров слотов, память зондов резервных слотов и улики
несущего трафик, кэш общих списков, номер такта живости и прошлый вердикт, вердикт самопроверки обвязки.
Писать их каждый такт незачем, а после перезапуска они набираются заново: пустой кэш списков открывает
поход за ними первым же тактом.

Память слота — одна запись на номер с моментом заведения строки слота (`SlotMem.born`): номер — место (таблица,
метка, линк), а не шлюз; снятый слот и новый шлюз под тем же номером — разные записи, и новый не наследует ни
окна, ни кэша зонда прежнего. Заводит и убирает записи только такт (`window.claim`) по своему чтению состава.

Таблицы слотов в образе службы хоста (`Memory.tables`) снимает тоже только такт — по факту «номера в составе нет»,
а не по намерению снимающего: строка слота уходит разными путями (снятие, откат нового слота, слияние копии), и
только такт видит их все. Образ читается один раз за жизнь процесса — так снимается и остаток прежней жизни.

Замки — внутри модуля: `mutation` — перестройка наборов и правил (сверка из такта и правка списка из
операции приходят одновременно, а пересборка — «прочитал — решил — записал»); `switch` — переключение
слота (автомат и рука из разных потоков: кто активный, маршрут и запись активного — одной парой).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Final, Sequence

from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.kernel.wiring import Bind, Role
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.routing._crew import Crew
from awgbot.agent.routing._host import Host
from awgbot.agent.routing._net import Net
from awgbot.agent.routing.needs import Nat, Provisioning
from awgbot.agent.routing.model import (DENYLIST, ENABLED, FAILOVER, FWMARK, LISTS_HOURS, LISTS_URLS, MIN_AVAIL,
                                        MIN_INTERVAL, PROBE_IDLE, PROBE_PORT, PROBE_SECONDS, PROBE_TARGETS,
                                        STANDBY_PROBE, TABLE, WINDOW)
from awgbot.agent.routing.store import LISTS_CACHE, Store
from awgbot.agent.slots import api as slots_api
from awgbot.agent.users import api as users_api
from awgbot.common.backoff import jitter

SYNC_JOB: Final = "routing.sync"                                          # сверка хоста с базой (`sync.tick`)


@dataclass
class SlotMem:
    born: str                                                             # момент заведения строки слота
    window: list[bool] = field(default_factory=list)                      # последние замеры (хороший?)
    standby_last: str | None = None                                       # вердикт последнего зонда; `None` — не было
    standby_next: float = 0.0                                             # когда следующий зонд (монотонные)
    evidence: Any = None                                                  # несущий трафик — улики по счётчикам линка
    cut: bool = False                                                     # неудача несущего — при молчащем линке


@dataclass
class Memory:
    slots: dict[int, SlotMem] = field(default_factory=dict)              # номер слота → память его поколения
    verdicts: dict[int, str] = field(default_factory=dict)                # слот → вердикт последнего замера такта
    lists: list[str] | None = None                                        # общие списки; `None` — ещё не качали
    tick: int | None = None                                               # номер такта живости; `None` — не было
    last_verdict: str | None = None                                       # вердикт несущего прошлого такта
    unrouted: bool = False                                                # маршрут несущего не встал — долг такту
    selfcheck: tuple[tuple[bool, Any, Any], float, int] | None = None    # вердикт, момент, отказов подряд
    recheck: bool = False                                                 # окружение правили — перепроверить
    unknown_told: bool = False                                            # «не узнана при „работает“» сказано
    provisioned: bool = False                                             # развёрнута этим процессом
    no_main: bool = False                                                 # «основного интерфейса нет» сказано
    tables: set[int] | None = None                                        # номера таблиц слотов в образе; `None` — не читан
    route_off: bool = False                                               # маршрут таблицы доступа снят при пустом составе
    route_told: tuple[Any, ...] | None = None                             # отказ его снятия, сказанный журналу; `None` — нет

    def routed(self) -> None:
        """Маршрут таблицы доступа снова ведётся в линк: следующий пустой состав снимает его заново, и отказ того
        снятия — новый случай, его строка журнала пишется снова."""
        self.route_off = False
        self.route_told = None


@dataclass
class Core:
    conf: Conf
    store: Store
    host: Host
    clock: Clock
    events: Emitter
    timer: Timer
    role: Role
    users: users_api.Api
    devices: devices_api.Api
    slots: slots_api.Api
    resolver: resolver_api.Api
    peers: peers_api.Ifaces
    configs: configs_api.Api
    health: health_api.Api
    mail: mail_api.Api
    nat: Bind[Nat]
    net: Net
    provisioning: Bind[Provisioning]
    crew: Crew                                                            # нити зондов слотов
    monotonic: Callable[[], float] = time.monotonic
    spread: Callable[[float], float] = jitter
    sleep: Callable[[float], None] = time.sleep
    mem: Memory = field(default_factory=Memory)
    mutation: Any = field(default_factory=threading.RLock)
    switch: Any = field(default_factory=threading.RLock)

    # ── настройки ────────────────────────────────────────────────────────────
    def on(self) -> bool:
        return bool(self.conf.get(ENABLED))

    def table(self) -> int:
        return int(self.conf.get(TABLE))

    def fwmark(self) -> int:
        return int(self.conf.get(FWMARK))

    def lists_held(self) -> list[str] | None:
        """Общий список: память процесса, а после старта — последний сохранённый; `None` — не было ни разу."""
        if self.mem.lists is None:
            raw = self.store.get(LISTS_CACHE)
            if raw:
                self.mem.lists = raw.split("\n")
        return self.mem.lists

    def lists_urls(self) -> list[str]:
        got: Sequence[object] = self.conf.get(LISTS_URLS) or ()
        return [str(u) for u in got if u]

    def lists_hours(self) -> int:
        return int(self.conf.get(LISTS_HOURS))

    def denylist(self) -> list[str]:
        got: Sequence[object] = self.conf.get(DENYLIST) or ()
        return [str(d) for d in got if d]

    def probe_targets(self) -> list[str]:
        got: Sequence[object] = self.conf.get(PROBE_TARGETS) or ()
        return [str(t) for t in got if t] or ["77.88.8.8", "8.8.8.8"]

    def probe_port(self) -> int:
        return int(self.conf.get(PROBE_PORT))

    def probe_seconds(self) -> int:
        return int(self.conf.get(PROBE_SECONDS))

    def idle_seconds(self) -> float:
        """Секунд между зондами несущего трафик слота, когда через линк никто не ходит; 0 — каждый такт."""
        return float(self.probe_seconds() * int(self.conf.get(PROBE_IDLE)))

    def standby_minutes(self) -> int:
        return int(self.conf.get(STANDBY_PROBE))

    def failover(self) -> bool:
        return bool(self.conf.get(FAILOVER))

    def window_size(self) -> int:
        return max(2, int(self.conf.get(WINDOW)))

    def min_avail(self) -> int:
        return int(self.conf.get(MIN_AVAIL))

    def min_interval(self) -> int:
        return int(self.conf.get(MIN_INTERVAL))

    # ── время ────────────────────────────────────────────────────────────────
    def epoch(self) -> int:
        return int(self.clock.now().timestamp())

    def elapsed(self, moment: str) -> float:
        """Секунд от момента хранения до «сейчас»; не разбирается — `ValueError`."""
        return self.clock.now().timestamp() - self.clock.parse(moment).timestamp()


__all__ = ["SYNC_JOB", "Core", "Memory", "SlotMem"]
