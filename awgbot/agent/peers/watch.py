"""watch.py — долгая задача `peers.watch`: ручная правка конфига интерфейса сервера.

Задача ждёт правку длинным чтением `iface.conf_wait` по `WATCH_S` подряд по каждому интерфейсу
сервера (основной и окно переезда, пока оно есть) — по интерфейсу свой поток, ожидания идут разом:
ожидание одного интерфейса не задерживает правку другого до своего срока. Служба хоста отвечает через
секунду тишины после последней записи (правка в редакторе идёт не одним `write`) и сама сверяет
отпечаток файла, если событий каталога нет. Свою запись служба хоста знает: она сверку не будит.

Ответ `foreign` с `known` — правка руками: сверка, событие `noted` (если сверка пиров не вернула —
тогда `restored`) и сброс памяти параметров. `foreign` без `known` (первый вызов процесса, служба
хоста перезапускалась) — правкой не считается: сверка и сброс, событие — только `restored`. Прошлая
сверка не довела дело — сверка на следующем ответе и без правки. Ответы разных интерфейсов
разбираются по одному: сверка охватывает все интерфейсы сразу. Отметки ответов — память задачи:
после перезапуска агента первый вызов идёт без отметки и даёт одну сверку. Служба хоста не ответила —
отказ уходит планировщику (он говорит о пропаже одной строкой и перезапускает задачу), а первый ответ после
пропажи — строка «на связи».
"""
from __future__ import annotations

import logging
import threading
from typing import Final

from awgbot.agent.kernel.host.errors import HostRefused, gone
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lanes
from awgbot.agent.peers.sweep import Sweeper
from awgbot.core.iface.model import WATCH_MAX
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.peers")

WATCH_S: Final = WATCH_MAX


class Watcher:
    def __init__(self, *, lanes: Lanes, host: Host, sweeper: Sweeper) -> None:
        self._lanes: Final = lanes
        self._host: Final = host
        self._sweeper: Final = sweeper
        self._seen: dict[str, str] = {}
        self._lock: Final = threading.Lock()              # разбор ответа и сверка — по одному
        self._cond: Final = threading.Condition()          # поток интерфейса кончился — повод задаче
        self._threads: dict[str, threading.Thread] = {}
        self._failed: list[BaseException] = []
        self._away = False                                 # служба хоста не ответила

    def run(self, stop: threading.Event) -> None:
        """Цикл до `stop`: поток на интерфейс, интерфейсы перечитываются по ходу. Поток интерфейса
        проверяет `stop` перед каждым длинным чтением и кончается, когда интерфейса не стало.
        Отказ службы хоста в потоке интерфейса — наружу задачи: планировщик перезапустит её с паузой,
        отметки останутся, потоки прочих интерфейсов ждут дальше. Остановка планировщика будит ожидание
        сразу (`poke` — побудка задачи)."""
        while not stop.is_set():
            names = self._names()
            with self._lock:
                for gone in set(self._seen) - set(names):
                    self._seen.pop(gone, None)
            with self._cond:
                for name in names:
                    thread = self._threads.get(name)
                    if thread is None or not thread.is_alive():
                        thread = threading.Thread(target=self._lane, args=(name, stop),
                                                  name=f"peers.watch:{name}", daemon=True)
                        self._threads[name] = thread
                        thread.start()
                if not self._failed and not stop.is_set():
                    self._cond.wait(timeout=WATCH_S)
                failed, self._failed = self._failed, []
            if failed:
                raise failed[0]

    def _names(self) -> list[IfName]:
        return [lane.name for lane in self._lanes.lanes()]

    def _lane(self, name: IfName, stop: threading.Event) -> None:
        """Поток интерфейса: длинные чтения подряд, пока интерфейс есть и задача идёт."""
        try:
            while not stop.is_set() and name in self._names():
                self.once(name)
        except BaseException as e:                        # noqa: BLE001 — отказ отдаётся задаче
            with self._cond:
                if isinstance(e, HostRefused) and gone(e.refusal):
                    self._away = True
                self._failed.append(e)
        finally:
            with self._cond:
                self._cond.notify_all()

    def poke(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def once(self, name: IfName) -> None:
        with self._lock:
            seen = self._seen.get(name)
        got = self._host.conf_wait(name, seen, WATCH_S)
        with self._cond:
            if self._away:
                self._away = False
                log.info("служба хоста на связи")
        with self._lock:
            self._seen[name] = got.rev
            if got.foreign:
                self._lanes.forget(name)
                self._sweeper.sweep(noted=name if got.known else None)
            elif self._sweeper.pending():
                self._sweeper.sweep()


__all__ = ["WATCH_S", "Watcher"]
