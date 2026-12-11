"""_ctx.py — что частям модуля migration отдаёт сборка: хранилище, часы, выпуск событий, просьбы планировщику,
сторона хоста, договоры нижних, места своих портов (берутся при вызове), манифест поставки и замок рычага.

Рычаг — одно действие за раз: включение, завершение и отмена идут из пула потоков вызовов, и двойное нажатие
или кнопка со старого экрана запускали бы второе включение параллельно первому (каждое устройство получило бы по
два двойника). Захват неблокирующий: второму — отказ с тем, что идёт, а не ожидание и повтор того же. Отказ —
`busy`, а не `failed`: `failed` хранится под ключом идемпотентности, и повтор тем же ключом после освобождения
рычага уже не исполнился бы.

Подготовка второго интерфейса — тоже одна за раз: её зовут и кнопка, и такт `migration.prepare`, а два подъёма разом
выбрали бы одно имя. Отметка «свежий подъём уже был», причина отказа и первое наблюдение «юнит поднимается» живут в
памяти процесса: причины требуют человека, повтор — кнопкой или следующим стартом.

Хвост завершения (запись поколения, гашение прежнего основного) доводится тактом наблюдения, но такт идёт каждые
20 с всю жизнь процесса, а хвост бывает раз в переезд: есть ли что доводить, помнит процесс (`Tail`), взводят его
повышение и шаг старта — в покое такт ради хвоста базу и `peers` не читает.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final, Iterator, Literal

from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.migration._host import Host
from awgbot.agent.migration.store import Store
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.proto.errors import ApiError

Doing = Literal["starting", "finishing", "cancelling"]
PREPARING: Final = "preparing"                          # `busy{why}`: второй интерфейс как раз поднимается
# `busy{why}`: переезд завершён, служба ждёт перезапуска — пройдёт само; до него процесс считает основным прежний
# интерфейс, и новое окно или включение легли бы на него
RESTART: Final = "restart"


def busy(why: str) -> ApiError:
    return ApiError("busy", {"why": why})


class Lever:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._doing: Doing | None = None

    @contextmanager
    def __call__(self, doing: Doing) -> Iterator[None]:
        if not self._lock.acquire(blocking=False):
            raise busy(self._doing or "starting")
        self._doing = doing
        try:
            yield
        finally:
            self._doing = None
            self._lock.release()


class Prep:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # попытка этой жизни процесса уже была — свежий подъём (такт или кнопка), отказ кнопки по хосту до имени
        # или сказанный тактом исход: дальше поднимает только кнопка
        self.tried = False
        self.why = ""                           # причина отказа, оставившего имя занятым: скажет исход сверки
        self.rising: tuple[str, datetime] | None = None   # имя, чей юнит «поднимается» без задания, и с какого момента

    def busy(self) -> bool:
        return self._lock.locked()

    @contextmanager
    def __call__(self) -> Iterator[None]:
        if not self._lock.acquire(blocking=False):
            raise busy(PREPARING)
        try:
            yield
        finally:
            self._lock.release()


class Tail:
    def __init__(self) -> None:
        self.gen = False                        # отметка недописанного поколения может стоять
        self.old = False                        # строка прежнего основного может стоять
        self.old_fails = 0                      # доводка прежнего основного: отказов подряд
        self.old_at = ""                        # …и момент, раньше которого её не повторять (пусто — тактом)
        self.old_said: set[str] = set()         # шаги, об отказе которых в этой серии журнал уже сказал
        # прежние основные, погашенные этим процессом, чья строка ещё стоит: повтор доводки (отказ резолвера, записей)
        # гашение не повторяет; после перезапуска — один повторный вызов, служба хоста его переносит
        self.old_gone: set[str] = set()
        # …и те, чей адрес резолвера этот процесс уже снял: повтор, ждущий гашения, резолвер не трогает
        self.old_dns: set[str] = set()
        self.decide = False                     # отметка ожидания перезапуска на старте ещё не разобрана
        self.gen_why = ""                       # причина отказа доводки поколения, уже сказанная в журнал
        # «интерфейс стал основным», чья транзакция со снятием ожидания перезапуска не прошла: интерфейс и адрес DNS
        # пользователей (пусто — не свой резолвер или не прочитан) и имя прежнего основного (пусто — не прочитано)
        self.tell: tuple[str, str, str] | None = None


@dataclass(frozen=True)
class Ctx:
    store: Store
    clock: Clock
    conf: Conf
    events: Emitter
    timer: Timer
    host: Host
    peers: peers_api.Api
    devices: devices_api.Api
    users: users_api.Api
    traffic: traffic_api.Api
    resolver: resolver_api.Api
    configs: configs_api.Api
    slots: slots_api.Api
    identity: identity_api.Api
    lock: Path | None
    listeners: sshaccess_api.Api | None = None   # кто слушает порт на хосте; нет — судим только по конфигам AWG
    lever: Lever = field(default_factory=Lever)
    prep: Prep = field(default_factory=Prep)
    tail: Tail = field(default_factory=Tail)


__all__ = ["PREPARING", "RESTART", "Ctx", "Doing", "Lever", "Prep", "Tail", "busy"]
