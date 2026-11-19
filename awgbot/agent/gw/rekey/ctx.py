"""ctx.py — общее исполнителей модуля gw.rekey: соседи, хранилище, часы, выпуск событий, порог «линк жив», замок
перехода.

Замок перехода (`lock`) держат все, кто переписывает запись перехода: слова сервера (`link_next`, `link_go`,
`link_cancel`), ответ человека, ответ сервера в новой сессии и такт. Такт его не ждёт: занят — шаг пропускается
(иначе такт, пришедший во время `link_go`, дал бы второе «вернул прежние»).
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.rekey.api import JoinSide
from awgbot.agent.gw.rekey.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import Bind

log = logging.getLogger("awgbot.agent.gw.rekey")


@dataclass
class Ctx:
    store: Store
    host: gwhost_api.Api
    ask: ask_api.Api
    channel: channel_api.Api
    join: Bind[JoinSide]
    clock: Clock
    events: Emitter
    max_age: Callable[[], int]                   # порог «линк жив», с: рукопожатие не старше
    lock: threading.RLock = field(default_factory=threading.RLock)

    def now(self) -> float:
        """Секунды эпохи по часам ядра — для сроков в записи перехода."""
        return self.clock.now().timestamp()


__all__ = ["Ctx", "log"]
