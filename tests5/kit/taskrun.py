"""Долгая задача модуля в потоке теста — как её запускает ядро: общая часть стендов канала (`gw/channel/_pipe.py`,
`slots/_pipe.py`)."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable


class TaskRun:
    """Задача `task` в своём потоке с первого мгновения; сбой задачи — в `error`, провал теста на остановке."""

    def __init__(self, task: Any) -> None:
        self.task = task
        self.stop = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._body, name=getattr(task, "name", "task"), daemon=True)
        self.thread.start()

    def _body(self) -> None:
        try:
            self.task.run(self.stop)
        except BaseException as e:            # noqa: BLE001 — сбой задачи — провал теста на остановке
            self.error = e

    def halt(self, timeout: float | None = None) -> bool:
        """Остановка: `stop` и ожидание не дольше `timeout` (по умолчанию — срок остановки ядра)."""
        from awgbot.agent.kernel.sched import TASK_STOP_S
        self.stop.set()
        self.thread.join(TASK_STOP_S if timeout is None else timeout)
        return not self.thread.is_alive()


def wait(cond: Callable[[], Any], timeout: float) -> Any:
    """Значение `cond()`, как только оно истинно (слово разбирает поток задачи); не дождались — последнее."""
    end = time.monotonic() + timeout
    value = cond()
    while not value and time.monotonic() < end:
        time.sleep(0.005)
        value = cond()
    return value


__all__ = ["TaskRun", "wait"]
