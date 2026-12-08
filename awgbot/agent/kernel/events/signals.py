"""signals.py — кольцо сигналов процесса и ожидание повода подписчиком.

Сигнал (`sig_*`) в базу не ложится: он уходит подписчикам после коммита транзакции, в которой назван
(откат — не уходит), тем же ответом, что события. Память — кольцо процесса (`SIGNALS_KEPT` последних):
номера идут подряд, с единицы от старта процесса; первый номер ответа больше названного + 1 — сигналы
пропущены (подписчик отстал больше кольца либо ответ потерялся), подписчик сбрасывает всю память. После
перезапуска агента подписчик видит номера сигналов с начала и считает, что изменилось всё (так же, как
после потери соединения).

Повод ожидания — номер под условной переменной: события выпущены и закоммичены, назван сигнал,
закоммичена транзакция, которая могла открыть придержанные строки. Подписчик читает номер повода
(`mark`) ДО чтения очереди и ждёт, пока номер не сменится (`wait`): повод, случившийся между чтением
очереди и ожиданием, уже сменил номер — ожидание кончается сразу. Номер у подписчика свой, а не у
потока: вызовы подписчика идут разными потоками пула.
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

    def mark(self) -> int:
        """Номер повода сейчас."""
        with self._cond:
            return self._gen

    def wait(self, seconds: float, *, since: int) -> bool:
        """Ждать не дольше `seconds`, пока номер повода не сменится с `since`; `True` — сменился (в
        том числе до вызова)."""
        with self._cond:
            if self._gen == since and seconds > 0:
                self._cond.wait_for(lambda: self._gen != since, timeout=seconds)
            return self._gen != since


__all__ = ["Ring"]
