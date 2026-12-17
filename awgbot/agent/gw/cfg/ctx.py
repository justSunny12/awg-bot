"""ctx.py — общее исполнителей модуля gw.cfg: соседи, хранилище, часы и память процесса.

Память процесса (не переживает перезапуск): с какого замера аплинк без свежего рукопожатия (окно «аплинк мёртв»
начинается заново после перезапуска агента — правило только по своему наблюдению) и момент последней шедшей
транзакции аплинка (пауза постановки тактом) — обе по монотонным часам сборки. Объект один на модуль: применение документа (поток канала)
и такт (поток монитора) видят одно наблюдение. Замок `answering` — порядок ответов серверу: применение документа
целиком, досказ «применено» тактом (`owed.py`) и ответ за аплинк, стоящий по записи (`uplink.tick`), не
перемежаются; такт замка не ждёт.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.cfg.store import Store
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.join import api as join_api

from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.settings import api as settings_api


@dataclass
class Memory:
    dead_since: float | None = None              # монотонные часы: с какого замера аплинк без свежего рукопожатия
    put_at: float | None = None                  # монотонные часы: последняя шедшая транзакция аплинка
    answering: threading.Lock = field(default_factory=threading.Lock)
    owed: str | None = None                      # отпечаток записи, поставленной тактом, чей ответ отдал документ,
                                                 # а тот мог уже ответить отказом: ответ — за следующим тактом


@dataclass
class Ctx:
    store: Store
    events: Emitter
    clock: Clock
    conf: Conf
    monotonic: Callable[[], float]
    host: host_api.Api

    join: join_api.Api
    channel: channel_api.Api
    identity: identity_api.Api
    mail: mail_api.Api
    settings: settings_api.Api
    telegram: telegram_api.Api
    memory: Memory = field(default_factory=Memory)


__all__ = ["Ctx", "Memory"]
