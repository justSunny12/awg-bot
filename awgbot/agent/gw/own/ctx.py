"""ctx.py — общее исполнителей модуля gw.own: соседи, хранилище, часы, замок своих списков, метка запуска,
очередь догрузки адресов.

Замок (`lock`) держат правка из чата, сверка на такте и применение канона: файлы своих списков пишет один из них
за раз, и сверка не видит половину чужой правки. Метка запуска (`run`) — одна на процесс: номера правок растут в
её пределах, новый процесс — новая метка (сервер отличает повтор после оборванной сессии от новой правки).
"""
from __future__ import annotations

import secrets
import threading
from collections import deque
from dataclasses import dataclass, field

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.own._host import Host
from awgbot.agent.gw.own.store import Store
from awgbot.agent.kernel.clock import Clock


@dataclass
class Ctx:
    host: Host
    gwhost: gwhost_api.Api
    channel: channel_api.Api
    store: Store
    clock: Clock
    lock: threading.RLock = field(default_factory=threading.RLock)
    run: str = ""
    fills: deque[tuple[str, ...]] = field(default_factory=deque)
    wake: threading.Condition = field(default_factory=threading.Condition)

    def run_id(self) -> str:
        if not self.run:
            self.run = secrets.token_hex(6)
        return self.run

    def fill_later(self, domains: tuple[str, ...]) -> None:
        """Адреса новых доменов «в туннель» — в набор фоном (вопрос резолверу по каждому не держит ни канал, ни
        замок списков); следующая догрузка ждёт предыдущую."""
        if not domains:
            return
        with self.wake:
            self.fills.append(domains)
            self.wake.notify_all()


__all__ = ["Ctx"]
