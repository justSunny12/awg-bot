"""gate.py — замок модуля службы хоста с ожиданием в счёт срока операции.

Команда ждёт замок своего ресурса не дольше доли своего класса времени
(`timeouts`): клиент дольше класса ответа не ждёт, а исполнитель начатое не
прерывает — команда, простоявшая за замком весь класс, исполнилась бы уже
после отказа `timeout`, и клиент не знал бы исхода. Не дождались — `busy{why:
lock}`: ничего не тронуто, повтор безопасен. Доля — треть класса; работе под
замком остаются две трети, и её сроки программ обязаны в них уложиться
(бюджет считает сам модуль).

Такт сверки замок не ждёт вовсе (`idle`): ресурс занят командой — такт его
пропускает и вернётся следующим кругом; иначе чтение класса «чтение»
простаивало бы за тактом, который держит замок работой масштаба «применение».
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Final, Iterator

from awgbot.common import timeouts
from awgbot.proto.errors import ApiError

READ: Final = 0.5                                  # чтение: класс 5 с, программе — до 4 с
APPLY: Final = timeouts.LOCAL_APPLY / 3
SCRIPT: Final = timeouts.LOCAL_SCRIPT / 3


class Gate:
    """Замок ресурса: `with gate:` — ожидание по умолчанию (`wait`), `with
    gate.within(с):` — своё (чтению — `READ`), `with gate.idle() as free:` —
    без ожидания (такт). `again` — замок того же потока берётся повторно."""

    def __init__(self, what: str, wait: float = APPLY, *, again: bool = False) -> None:
        self._what: Final = what
        self._wait: Final = wait
        self._lock: Final = threading.RLock() if again else threading.Lock()

    def __enter__(self) -> None:
        self._take(self._wait)

    def __exit__(self, *exc: object) -> None:
        self._lock.release()

    @contextmanager
    def within(self, wait: float) -> Iterator[None]:
        self._take(wait)
        try:
            yield
        finally:
            self._lock.release()

    @contextmanager
    def idle(self) -> Iterator[bool]:
        """Такт: замок, если свободен. В блок входит и без замка — с `False`:
        вызывающий обязан выйти, ничего не тронув."""
        free = self._lock.acquire(blocking=False)
        try:
            yield free
        finally:
            if free:
                self._lock.release()

    def _take(self, wait: float) -> None:
        if not self._lock.acquire(timeout=max(0.0, wait)):
            raise ApiError("busy", {"why": "lock", "what": self._what, "seconds": int(wait)})
