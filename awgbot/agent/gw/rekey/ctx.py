"""ctx.py — общее исполнителей модуля gw.rekey: соседи, хранилище, часы, выпуск событий, замок перехода.

Замок перехода (`lock`) держат все, кто переписывает запись перехода: слова сервера (`link_next`, `link_go`,
`link_cancel`), ответ сервера в новой сессии и такт. Такт его не ждёт: занят — шаг пропускается
(иначе такт, пришедший во время `link_go`, дал бы второе «вернул прежние»).

Сроки ответа сервера (`switched_at`, `go_at`) этот процесс считает монотонными часами (`mark`, `since`): шлюз без часов
реального времени переключают сразу после загрузки, и синхронизация посреди срока сорвала бы смену. После перезапуска
остаются моменты записи: момент позже часов — срок вышел.

Память процесса — моменты последнего замера рукопожатия (`read_at`) и последней сверки «конфиг вытеснен»
(`conf_at`), монотонные секунды. В запись перехода они не идут: замер раз в полминуты переписывал бы базу на
карте сутки поиска, а после перезапуска агента первый замер сразу — безвредно.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.rekey.needs import JoinSide
from awgbot.agent.gw.rekey.store import Rec, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import Bind

log = logging.getLogger("awgbot.agent.gw.rekey")


@dataclass
class Ctx:
    store: Store
    host: gwhost_api.Api
    channel: channel_api.Api
    join: Bind[JoinSide]
    clock: Clock
    events: Emitter
    lock: threading.RLock = field(default_factory=threading.RLock)
    read_at: float | None = None                   # последний замер живого рукопожатия в поиске
    conf_at: float | None = None                   # последняя сверка живого конфига на «вытеснен»
    monotonic: Callable[[], float] = time.monotonic
    marks: dict[str, tuple[float, float]] = field(default_factory=dict)   # поле записи → (его значение, монотонные)

    def now(self) -> float:
        """Секунды эпохи по часам ядра — для сроков в записи перехода."""
        return self.clock.now().timestamp()

    def mark(self, key: str) -> float:
        """Момент для поля `key` записи перехода; срок от него этот процесс считает монотонными часами."""
        at = self.now()
        self.marks[key] = (at, self.monotonic())
        return at

    def since(self, st: Rec, key: str) -> float:
        """Секунд от момента поля `key`: своего — монотонными часами, записанного прежним процессом — часами хоста
        (момент позже часов — срок вышел: сколько прошло, не узнать, а ждать на неработающих ключах нельзя)."""
        at = st.get(key)
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            return 0.0
        own = self.marks.get(key)
        if own is not None and own[0] == at:
            return self.monotonic() - own[1]
        gone = self.now() - float(at)
        return gone if gone >= 0 else math.inf


__all__ = ["Ctx", "log"]
