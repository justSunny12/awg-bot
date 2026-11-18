"""watch.py — долгая задача `peers.watch`: ручная правка конфига интерфейса сервера.

Задача ждёт правку длинным чтением `iface.conf_wait` по `WATCH_S` подряд по каждому интерфейсу
сервера (основной, затем окно переезда, пока оно есть). Служба хоста отвечает через секунду тишины
после последней записи (правка в редакторе идёт не одним `write`) и сама сверяет отпечаток файла,
если событий каталога нет. Свою запись служба хоста знает: она сверку не будит.

Ответ `foreign` с `known` — правка руками: сверка, событие `noted` (если сверка пиров не вернула —
тогда `restored`) и сброс памяти параметров. `foreign` без `known` (первый вызов процесса, служба
хоста перезапускалась) — правкой не считается: сверка и сброс, событие — только `restored`. Прошлая
сверка не довела дело — сверка на следующем ответе и без правки. Отметки ответов — память задачи:
после перезапуска агента первый вызов идёт без отметки и даёт одну сверку.
"""
from __future__ import annotations

import threading
from typing import Final

from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lanes
from awgbot.agent.peers.sweep import Sweeper
from awgbot.core.iface.model import WATCH_MAX
from awgbot.proto.types import IfName

WATCH_S: Final = WATCH_MAX


class Watcher:
    def __init__(self, *, lanes: Lanes, host: Host, sweeper: Sweeper) -> None:
        self._lanes: Final = lanes
        self._host: Final = host
        self._sweeper: Final = sweeper
        self._seen: dict[str, str] = {}

    def run(self, stop: threading.Event) -> None:
        """Цикл до `stop`: проверяется перед каждым длинным чтением. Отказ службы хоста — наружу:
        планировщик перезапустит задачу с паузой, отметки останутся."""
        while not stop.is_set():
            names = [lane.name for lane in self._lanes.lanes()]
            for gone in set(self._seen) - set(names):
                self._seen.pop(gone, None)
            for name in names:
                if stop.is_set():
                    return
                self.once(name)

    def once(self, name: IfName) -> None:
        got = self._host.conf_wait(name, self._seen.get(name), WATCH_S)
        self._seen[name] = got.rev
        if got.foreign:
            self._lanes.forget(name)
            self._sweeper.sweep(noted=name if got.known else None)
        elif self._sweeper.pending():
            self._sweeper.sweep()


__all__ = ["WATCH_S", "Watcher"]
