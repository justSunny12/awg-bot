"""ctx.py — общее исполнителей модуля gw.lan: соседи, хранилище, часы, замок списков и память процесса.

Замок списков (`lists_lock`) держат и своя задача (кнопка, такт), и применение фидов из канала: задание списков у
службы хоста одно за раз, и фиды, пришедшие каналом посреди ручного обновления, ждут его конца и применяются сами,
а не получают «занято».
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.lan._host import Host
from awgbot.agent.gw.lan.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter


@dataclass
class Parts:
    """Сборка фидов из слов-частей: отпечаток, сколько частей, что пришло."""
    digest: str = ""
    total: int = 0
    got: dict[int, str] = field(default_factory=dict)


@dataclass
class Ctx:
    host: Host
    gwhost: gwhost_api.Api
    channel: channel_api.Api
    store: Store
    events: Emitter
    clock: Clock
    monotonic: Callable[[], float] = time.monotonic
    clock_base: float | None = None                # часы хоста минус монотонные на прошлом такте: шаг часов
    lists_lock: threading.Lock = field(default_factory=threading.Lock)
    upstream_prev: tuple[int, int] | None = None   # (отправлено, без ответа) прошлого такта
    upstream_ok: bool | None = None                # последний вердикт апстрима; тишина его держит
    parts: Parts = field(default_factory=Parts)


__all__ = ["Ctx", "Parts"]
