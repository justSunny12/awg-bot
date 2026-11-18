"""signals.py — кольцо сигналов процесса и ожидание повода подписчиком.

Сигнал (`sig_*`) в базу не ложится: он уходит подписчикам после коммита транзакции, в которой назван
(откат — не уходит), тем же ответом, что события. Память — кольцо процесса: номера с единицы от старта
процесса; после перезапуска агента подписчик видит номера сигналов с начала и считает, что изменилось
всё (так же, как после потери соединения).

Повод ожидания — счётчик под условной переменной: события выпущены и закоммичены, назван сигнал,
закоммичена транзакция, которая могла открыть придержанные строки. Подписчик ждёт «повода с прошлого
своего ожидания»: поток помнит, до какого счёта он уже дождался, и повод, случившийся между его
чтением очереди и следующим ожиданием, не теряется.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Final, Mapping

from . import SIGNALS_KEPT, Signal


class Ring:
    """Сигналы и поводы ожидания одного процесса."""

    def __init__(self, kept: int = SIGNALS_KEPT) -> None:
        self._cond: Final = threading.Condition()
        self._ring: deque[Signal] = deque(maxlen=max(1, int(kept)))
        self._n = 0
        self._gen = 0
        self._seen: Final = threading.local()      # до какого счёта поводов дождался этот поток

    def put(self, name: str, fields: Mapping[str, object]) -> Signal:
        """Сигнал в кольцо и повод ожидающим."""
        with self._cond:
            self._n += 1
            one = Signal(self._n, name, dict(fields))
            self._ring.append(one)
            self._gen += 1
            self._cond.notify_all()
        return one

    def poke(self) -> None:
        """Повод ожидающим без сигнала (событие закоммичено, отметка могла открыть строку)."""
        with self._cond:
            self._gen += 1
            self._cond.notify_all()

    def after(self, n: int) -> tuple[Signal, ...]:
        """Сигналы с номером больше `n` из тех, что ещё в кольце."""
        with self._cond:
            return tuple(s for s in self._ring if s.n > n)

    def wait(self, seconds: float) -> bool:
        """Ждать повода не дольше `seconds`; `True` — повод был (в том числе уже случившийся после
        прошлого ожидания этого потока)."""
        with self._cond:
            seen = getattr(self._seen, "gen", None)
            start = self._gen if seen is None else seen
            if self._gen == start and seconds > 0:
                self._cond.wait_for(lambda: self._gen != start, timeout=seconds)
            self._seen.gen = self._gen
            return self._gen != start


__all__ = ["Ring"]
