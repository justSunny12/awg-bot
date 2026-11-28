"""ctx.py — общее исполнителей модуля gw.rekey: соседи, хранилище, часы, выпуск событий, замок перехода.

Замок перехода (`lock`) держат все, кто переписывает запись перехода: слова сервера (`link_next`, `link_go`,
`link_cancel`), ответ человека, ответ сервера в новой сессии и такт. Такт его не ждёт: занят — шаг пропускается
(иначе такт, пришедший во время `link_go`, дал бы второе «вернул прежние»).

Память процесса — моменты последнего замера рукопожатия (`read_at`) и последней сверки «конфиг вытеснен»
(`conf_at`), секунды эпохи по часам ядра. В запись перехода они не идут: замер раз в полминуты переписывал бы базу на
карте сутки поиска, а после перезапуска агента первый замер сразу — безвредно.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.rekey.needs import JoinSide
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
    lock: threading.RLock = field(default_factory=threading.RLock)
    read_at: float | None = None                   # последний замер живого рукопожатия в поиске
    conf_at: float | None = None                   # последняя сверка живого конфига на «вытеснен»

    def now(self) -> float:
        """Секунды эпохи по часам ядра — для сроков в записи перехода."""
        return self.clock.now().timestamp()


__all__ = ["Ctx", "log"]
