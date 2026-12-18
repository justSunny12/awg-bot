"""_ctx.py — что частям модуля updates отдаёт сборка: роль, хранилище, часы, настройки, выпуск событий, просьбы
планировщику, сторона хоста, сеть наружу, места своих портов (берутся при вызове), договоры нижних (у шлюза слотов,
маршрутизации и переезда нет — `None`), порт «можно ли убирать снимок» (у сервера нет — всегда можно), манифест
поставки и память процесса.

Память процесса: замок выбора цели и хода набора (плановая проверка, кнопка, слово шлюза и такт решают в разных
потоках — выбор и запись его итога идут под одним замком, иначе поздний поток перетёр бы свежий вывод
устаревшим); отметка процесса (шаг сервера, начатый этим процессом, ещё не мог дойти до конца) и момент его
старта; отметка жизни — одна на процесс; почему ход стоит — по номеру хода (строка журнала при смене причины);
пометка «такт набора разбужен делом» (приветствие шлюза, его ответ, кнопка, старт процесса); пометка «слово хода
изменилось решением вне такта» (решение записано и сказано сразу, слово хода дополняет такт).
"""
from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.kernel.wiring import Bind, Role
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import needs
from awgbot.agent.updates._host import Host
from awgbot.agent.updates._net import Net
from awgbot.agent.updates.store import Store


@dataclass
class Memory:
    started: datetime
    lock: threading.RLock = field(default_factory=threading.RLock)
    proc: str = field(default_factory=lambda: secrets.token_hex(6))
    alive_lock: threading.Lock = field(default_factory=threading.Lock)
    alive_done: bool = False
    waits: dict[str, dict[str, Any]] = field(default_factory=dict)
    live: bool = False                                   # слово хода изменилось решением вне такта — дополнит такт
    kick: bool = True                                    # такт набора разбужен делом: первый после старта — тоже
    sweep_gate: str = "yes"                              # последнее «можно ли убирать снимок» — строка журнала раз на состояние
    unlisted: str = ""                                   # выпуск набора не из списка — строка журнала раз на значение


@dataclass(frozen=True)
class Ctx:
    role: Role
    store: Store
    clock: Clock
    conf: Conf
    events: Emitter
    timer: Timer
    host: Host
    net: Net
    slots: slots_api.Api | None
    routing: routing_api.Api | None
    migration: migration_api.Api | None
    telegram: telegram_api.Api | None
    sweep: Bind[needs.SweepGate] | None
    lock: Path | None
    mem: Memory

    @property
    def fleet(self) -> bool:
        """Сборка ведёт набор: сервер со слотами."""
        return self.role == "server" and self.slots is not None


__all__ = ["Ctx", "Memory"]
