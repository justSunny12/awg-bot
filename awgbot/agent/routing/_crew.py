"""_crew.py — нити зондов слотов: одни на всю жизнь процесса.

Замеры слотов идут разом, каждый в своей нити, и нить читает базу. Соединение с базой у каждой нити своё
(`kernel/db.py`), поэтому нити, заведённые на один ход, открывали бы базу заново каждым ходом ради одной строки —
круглые сутки, раз в `app.routing.probe_seconds`. Нити заводятся по надобности и не больше, чем бывает слотов:
каждому слоту хода своя, никто не ждёт чужого замера.

Нити пула — не демоны и простаивают до закрытия: незакрытый пул держал бы остановку процесса до её предела. На
остановке (`Halt`) пул закрывается без отмены: начатый замер доводится до конца, простаивающие нити уходят сразу. Ход,
дошедший до замера уже после остановки, меряет так же, нитями на один раз: ответ «не меряли» сошёл бы за «слоты молчат».
"""
from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Callable, Final, Mapping, TypeVar

from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.slots.model import SLOTS_MAX

T = TypeVar("T")


def _pool() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=SLOTS_MAX, thread_name_prefix="routing-probe")


class Crew:
    def __init__(self, halt: Halt) -> None:
        self._lock: Final = threading.Lock()           # закрытый посреди раздачи пул её оборвал бы
        self._pool: ThreadPoolExecutor | None = _pool()
        halt.on(self._close)

    def _close(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False)

    def each(self, work: Mapping[int, Callable[[], T]]) -> dict[int, T]:
        """Исполнить всё разом; ответ — когда кончились все, в порядке `work`. Отказ одного — исключением, и тоже после
        остальных: за спиной ушедшего хода замеров не остаётся."""
        with self._lock:
            pool = self._pool or _pool()
            futs: dict[int, Future[T]] = {k: pool.submit(fn) for k, fn in work.items()}
            if pool is not self._pool:
                pool.shutdown(wait=False)              # на один раз: принятое дойдёт, и нити уйдут
        wait(futs.values())
        return {k: f.result() for k, f in futs.items()}


__all__ = ["Crew"]
