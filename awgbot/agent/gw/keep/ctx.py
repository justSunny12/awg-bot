"""ctx.py — общее исполнителей модуля gw.keep: соседи, хранилище, часы и память процесса.

Память процесса: ответил ли сервер в этой сессии на поля `keep_*` привета (`answered`) и можно ли слать своё
(`ready`) — своё до ответа не шлётся (иначе умолчания новой установки перетёрли бы блок слота на сервере), и после
ответа `keep_back`, который повесил вопрос или не применился, — тоже; новая сессия начинает заново. Замок
отправки (`lock`): блок шлёт и ответ сервера (поток канала), и такт — одна отправка за раз.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.cfg import api as cfg_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.keep.store import Store
from awgbot.agent.gw.sshaccess import api as ssh_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.settings import api as settings_api


@dataclass
class Ctx:
    store: Store
    events: Emitter
    clock: Clock
    host: host_api.Api
    kept: settings_api.Api
    ssh: ssh_api.Api
    mail: mail_api.Api
    cfg: cfg_api.Api
    join: join_api.Api
    ask: ask_api.Api
    channel: channel_api.Api
    jitter: Callable[[float, float], float]
    answered: bool = False
    ready: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


__all__ = ["Ctx"]
