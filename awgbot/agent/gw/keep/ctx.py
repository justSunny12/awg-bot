"""ctx.py — общее исполнителей модуля gw.keep: соседи, хранилище, часы и память процесса.

Память процесса: можно ли слать своё (`ready`) — до ответа сервера на поля `keep_*` привета своё не шлётся (иначе
умолчания новой установки перетёрли бы блок слота на сервере), и после `keep_back`, который не применился, — тоже;
новая сессия начинает заново. Замок
отправки (`lock`): блок шлёт и ответ сервера (поток канала), и такт — одна отправка за раз.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.keep.store import Store
from awgbot.agent.gw.sshaccess import api as ssh_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter


@dataclass
class Ctx:
    store: Store
    events: Emitter
    clock: Clock
    host: host_api.Api
    ssh: ssh_api.Api
    join: join_api.Api
    channel: channel_api.Api
    jitter: Callable[[float, float], float]
    ready: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


__all__ = ["Ctx"]
