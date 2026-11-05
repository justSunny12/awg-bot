"""workers.py — потоки исполнителя: свой пул и доля каждого класса клиентов.

Методы `Api` синхронные и идут в потоках. Пул у исполнителя свой, а не общий
пул цикла событий, и поделен между классами клиентов: у каждого класса своя
доля потоков, сумма долей — размер пула. Клиент одного класса, занявший все
свои потоки долгими вызовами, не отнимает их у другого: команда терминала
дозовётся, как бы ни был занят бот. Вызов сверх доли не ждёт в очереди, а
сразу получает отказ `busy` — память исполнителя не растёт от клиента,
который шлёт быстрее, чем читает.
"""
from __future__ import annotations

import asyncio
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Final, Mapping, TypeVar

from awgbot.proto.errors import ApiError

T = TypeVar("T")


class Workers:
    def __init__(self, shares: Mapping[str, int], *, name: str = "awgbot-api") -> None:
        """`shares` — сколько вызовов одновременно вправе исполнять каждый класс клиентов."""
        if not shares or any(n < 1 for n in shares.values()):
            raise ValueError("доля класса — не меньше одного потока")
        self._shares: Final = dict(shares)
        self._busy: dict[str, int] = {cls: 0 for cls in shares}
        self._lock: Final = threading.Lock()
        self._pool: Final = ThreadPoolExecutor(max_workers=sum(shares.values()), thread_name_prefix=name)

    def _take(self, cls: str) -> None:
        with self._lock:
            if cls not in self._shares:
                raise ApiError("denied", {"why": "class"})
            if self._busy[cls] >= self._shares[cls]:
                raise ApiError("busy", {"retry": True, "why": "исполнитель занят"})
            self._busy[cls] += 1

    def _give(self, cls: str) -> None:
        with self._lock:
            self._busy[cls] -= 1

    def busy(self, cls: str) -> int:
        with self._lock:
            return self._busy.get(cls, 0)

    async def run(self, cls: str, fn: Callable[..., T], *args: object) -> T:
        """Исполнить в потоке из доли класса; доля занята — `busy`. Отмена
        ожидающей задачи поток не прерывает: работа доводится до конца, итог
        достаётся `done`-обработчику вызывающего через `asyncio.shield`."""
        self._take(cls)
        context = contextvars.copy_context()

        def work() -> T:
            try:
                return context.run(fn, *args)
            finally:
                self._give(cls)

        try:
            future = asyncio.get_running_loop().run_in_executor(self._pool, work)
        except BaseException:
            self._give(cls)
            raise
        return await future

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
