"""_ctx.py — что частям модуля backups отдаёт сборка: хранилище, ядро, часы, настройки, выпуск событий,
просьбы планировщику, сторона хоста, договоры нижних, пути и память процесса.

Память процесса (`Live`) — то, что в базу не пишется: какие копии отданы на доставку и что закроет
доставка каждой (месяц месячной копии, отметка копии по событию), идёт ли восстановление в этом процессе,
о каком отказе службы хоста при копии по событию уже сказано, сборки копий, едущих каналом шлюза.
Перезапуск её забывает: месяц, не закрытый доставкой, догон на старте снимет заново.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from awgbot.agent.backups._host import Host
from awgbot.agent.backups._words import Words
from awgbot.agent.backups.store import Store
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api


@dataclass(frozen=True)
class Paths:
    """Где модуль держит файлы: `data` — каталог данных агента (маркеры итога восстановления, файл
    следов интерфейса восстановленной копии); `copies` — каталог копий (копии, отложенная копия,
    подготовленное восстановление); `conf` — каталог частей (файлы настроек агента в копии; `None` —
    настроек в копии нет)."""
    data: Path
    copies: Path
    conf: Path | None


@dataclass
class Live:
    months: dict[str, str] = field(default_factory=dict)      # момент снятия месячной копии → её месяц
    events: dict[str, str] = field(default_factory=dict)      # момент снятия копии по отметке → момент отметки
    event_sent: str = ""                                       # отметка, чья копия уже отдана на доставку
    running: bool = False                                      # восстановление в этом процессе запущено или готовится
    # запрос запуска ушёл службе хоста, а ответа нет (срок, служба недоступна): юнит мог встать — признак
    # «идёт» не снят, подготовленное лежит; следующее обращение сверит это с занятостью установщика
    unsure: bool = False
    seq: int = 0                                               # счёт начал осмотров и отзывов отложенных копий
    # отпечаток → (счёт, момент монотонных часов) отзыва: осмотр, начатый до отзыва, копию не откладывает
    revoked: dict[str, tuple[int, float]] = field(default_factory=dict)
    host_told: str = ""                                        # отказ службы хоста копии по отметке, о котором сказано
    lock: threading.Lock = field(default_factory=threading.Lock)
    # признак «идёт» и отложенные копии: проверка и установка признака, вытеснение прежних отложенных
    restoring: threading.Lock = field(default_factory=threading.Lock)
    # осмотр — расшифровка фразой (argon2, сотни мегабайт памяти): один на весь сервер за раз — из чата,
    # с терминала и через шлюз
    inspecting: threading.Lock = field(default_factory=threading.Lock)


@dataclass(frozen=True)
class Ctx:
    store: Store
    kernel: Kernel
    clock: Clock
    conf: Conf
    events: Emitter
    timer: Timer
    host: Host
    identity: identity_api.Api
    mail: mail_api.Api
    telegram: telegram_api.Api
    slots: slots_api.Api
    peers: peers_api.Ifaces
    updates: updates_api.Api
    configs: configs_api.Api | None
    words: Words | None
    paths: Paths
    monotonic: Callable[[], float]
    actor: Callable[[], str | None] = lambda: None     # актор текущего вызова (`kernel.actor.call_actor`)
    live: Live = field(default_factory=Live)
    routing: routing_api.Api | None = None             # обвязка доступа через шлюзы после восстановления


__all__ = ["Ctx", "Live", "Paths"]
