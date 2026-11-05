"""workers.py — потоки исполнителя: свой пул и доля каждого класса клиентов.

Методы `Api` синхронные и идут в потоках. Пул у исполнителя свой, а не общий
пул цикла событий, и поделен между классами клиентов: у каждого класса своя
доля потоков, сумма долей — размер пула. Клиент одного класса, занявший все
свои потоки долгими вызовами, не отнимает их у другого: команда терминала
дозовётся, как бы ни был занят бот.

Вызов сверх доли ждёт места недолго и в короткой очереди; не дождался или
очередь полна — отказ `busy`. Память исполнителя не растёт от клиента,
который шлёт быстрее, чем исполнитель успевает, а всплеск в пределах
очереди проходит без отказов.

Доля возвращается при любом исходе: работа закончилась, упала или была
отменена до того, как поток её взял. Отмена ожидающего начатую работу не
прерывает: она доводится до конца, а её итог получает обработчик `discard`
(закрыть дескриптор при ответе, который уже некому отдать).
"""
from __future__ import annotations

import asyncio
import collections
import contextvars
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, Final, Mapping, TypeVar

from awgbot.proto.errors import ApiError

T = TypeVar("T")


class Workers:
    def __init__(self, shares: Mapping[str, int], *, name: str = "awgbot-api", queue: int = 2) -> None:
        """`shares` — сколько вызовов одновременно вправе исполнять каждый
        класс клиентов; `queue` — во сколько раз ждущих может быть больше доли."""
        if not shares or any(n < 1 for n in shares.values()):
            raise ValueError("доля класса — не меньше одного потока")
        self._shares: Final = dict(shares)
        self._queue: Final = queue
        self._busy: dict[str, int] = {cls: 0 for cls in shares}
        self._waiting: dict[str, collections.deque[asyncio.Future[None]]] = {
            cls: collections.deque() for cls in shares}
        self._lock: Final = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pool: Final = ThreadPoolExecutor(max_workers=sum(shares.values()), thread_name_prefix=name)

    @property
    def classes(self) -> frozenset[str]:
        return frozenset(self._shares)

    def busy(self, cls: str) -> int:
        with self._lock:
            return self._busy.get(cls, 0)

    def _take(self, cls: str) -> bool:
        with self._lock:
            if self._busy[cls] >= self._shares[cls]:
                return False
            self._busy[cls] += 1
            return True

    async def _admit(self, cls: str, wait: float) -> None:
        if cls not in self._shares:
            raise ApiError("denied", {"why": "class"})
        waiting = self._waiting[cls]
        if not waiting and self._take(cls):                      # есть ждущие — в очередь за ними, а не мимо
            return
        if wait <= 0 or len(waiting) >= self._queue * self._shares[cls]:
            raise ApiError("busy", {"retry": True, "why": "executor"})
        slot: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        waiting.append(slot)
        try:
            async with asyncio.timeout(wait):
                await slot
        except BaseException as e:
            if slot in waiting:
                waiting.remove(slot)
            if slot.done() and not slot.cancelled():
                self._release(cls)                               # место уже отдали нам, а мы ушли
            if isinstance(e, TimeoutError):
                raise ApiError("busy", {"retry": True, "why": "executor"}) from None
            raise

    def _release(self, cls: str) -> None:
        """Вернуть место доли и отдать его первому ждущему (из любого потока)."""
        with self._lock:
            self._busy[cls] -= 1
        loop = self._loop
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._hand, cls)
            except RuntimeError:                                 # цикл событий уже закрыт
                pass

    def _hand(self, cls: str) -> None:
        waiting = self._waiting[cls]
        while waiting and self._take(cls):
            slot = waiting.popleft()
            if slot.done():
                self._release_quiet(cls)
                continue
            slot.set_result(None)

    def _release_quiet(self, cls: str) -> None:
        with self._lock:
            self._busy[cls] -= 1

    async def run(self, cls: str, fn: Callable[..., T], *args: object, wait: float = 0.0,
                  discard: Callable[[T], None] | None = None) -> T:
        """Исполнить в потоке из доли класса. `wait` — сколько ждать места;
        не дождался — `busy`. `discard` — что сделать с итогом, если
        ожидавшего отменили, а работа уже шла."""
        self._loop = asyncio.get_running_loop()
        await self._admit(cls, wait)
        context = contextvars.copy_context()
        try:
            job: Future[T] = self._pool.submit(context.run, fn, *args)
        except BaseException:
            self._release(cls)
            raise
        job.add_done_callback(lambda _done: self._release(cls))  # и при отмене до старта — тоже
        try:
            return await asyncio.shield(asyncio.wrap_future(job))
        except asyncio.CancelledError:
            if not job.cancel() and discard is not None:         # работа уже идёт: итог отдать некому
                job.add_done_callback(lambda done: _discard(done, discard))
            raise

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def _discard(done: "Future[T]", discard: Callable[[T], None]) -> None:
    if not done.cancelled() and done.exception() is None:
        discard(done.result())
