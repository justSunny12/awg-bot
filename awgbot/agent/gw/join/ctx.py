"""ctx.py — общее исполнителей модуля gw.join: соседи, хранилище, часы, имя машины, замок сопряжения и память
процесса сессии сопряжения.

Память процесса (`Live`) — то, что живёт, пока жива сессия сопряжения, и в базу не идёт: эфемерная пара этой
сессии, ключ ящика сопряжения (из общего секрета пары и сервера), код подтверждения для экрана терминала и сколько
попыток осталось; не раньше какого момента снова спрашивать полную обвязку, которая ещё ставится или занята; текст последнего отказа полной обвязки (причина
`plumbing` в ходе терминала: запись сопряжения её не несёт — круг повтора без коммита, а после перезапуска причина не
известна до первого круга); кончилось ли сопряжение в нынешней сессии (её
привет шёл без полей копии настроек — ответ сервера на конец сопряжения переподключает канал). Код и ключ ящика —
секреты:
ни в журнал, ни в события, ни в отказы.

Новая команда подключения обнуляет всю память процесса (`Live.reset`), и срок повтора полной обвязки тоже: это
память прежнего сопряжения, новое в `keyed` ставит обвязку сразу.

Порядок замков: замок перехода `gw.rekey` → замок сопряжения (порт `JoinSide.fixed()` зовётся под первым). Под
замком сопряжения из `gw.rekey` можно звать только чтения без его замка (`state`, `busy`), иначе — взаимная
блокировка с фиксацией.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.join.needs import Past
from awgbot.agent.gw.join.store import Store
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Bind

log = logging.getLogger("awgbot.agent.gw.join")


@dataclass
class Live:
    eph: tuple[bytes, bytes] | None = None       # (закрытый, открытый) — пара нынешней сессии сопряжения
    kp: bytes | None = None                      # ключ ящика сопряжения
    code: str = ""                               # код для экрана терминала («K7F-2QX»)
    left: int | None = None                      # осталось попыток ввода кода
    install_after: float = 0.0                   # полную обвязку спросить снова не раньше (секунды эпохи)
    plumbing: str = ""                           # текст последнего отказа полной обвязки (пусто — отказа не было)
    ended_here: bool = False                     # сопряжение кончилось в нынешней сессии (её привет — без копии)

    def reset(self) -> None:
        self.eph, self.kp, self.code, self.left = None, None, "", None
        self.install_after, self.plumbing = 0.0, ""


@dataclass
class Ctx:
    store: Store
    host: gwhost_api.Api
    rekey: rekey_api.Api
    channel: channel_api.Api
    identity: identity_api.Api
    clock: Clock
    hostname: Callable[[], str]
    past: Bind[tuple[Past, ...]]                 # держатели присланного прежним сервером (порт `needs.Past`)
    live: Live = field(default_factory=Live)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def now(self) -> float:
        """Секунды эпохи по часам ядра (срок токена — секунды эпохи)."""
        return self.clock.now().timestamp()


__all__ = ["Ctx", "Live", "log"]
