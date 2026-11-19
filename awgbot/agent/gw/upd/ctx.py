"""ctx.py — общее исполнителей модуля gw.upd: соседи, хранилище, часы, выпуск событий, швы ожидания и сдвига, метка
процесса, замок команды, побудка долгой задачи.

Метка процесса (`proc`) — одна на процесс: ступень, поставленная этим процессом, ещё не могла перезапустить его
установщиком (тот же процесс видит свою ступень «в работе», пока установщик жив). Замок (`lock`) держат слова сервера
и долгая задача, переписывая команду.
"""
from __future__ import annotations

import logging
import secrets
import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.upd.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.updates import api as updates_api

log = logging.getLogger("awgbot.agent.gw.upd")

Wait = Callable[[threading.Event, float], bool]


@dataclass
class Ctx:
    store: Store
    updates: updates_api.Api
    rekey: rekey_api.Api
    channel: channel_api.Api
    clock: Clock
    events: Emitter
    wait: Wait
    jitter: Callable[[float, float], float]
    proc: str = field(default_factory=lambda: secrets.token_hex(6))
    lock: threading.RLock = field(default_factory=threading.RLock)
    wake: threading.Event = field(default_factory=threading.Event)
    resume: bool = False                         # сессия открылась: довести команду (долгая задача)

    def now(self) -> float:
        return self.clock.now().timestamp()

    def kick(self, resume: bool = False) -> None:
        if resume:
            self.resume = True
        self.wake.set()


__all__ = ["Ctx", "Wait", "log"]
