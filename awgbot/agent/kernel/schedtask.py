"""schedtask.py — долгие задачи модулей (`sched.Task`): поток на задачу от старта до остановки процесса,
перезапуск с растущей паузой, побудка на остановку; и затвор такта (`Slot`) — состояние одного такта у планировщика.

Правила — шапка `sched.py` (`Task`). Задачи регистрирует и запускает планировщик (`schedrun.Scheduler`); задача
идёт работой процесса (`Flight.work`), и остановка её ждёт.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, Iterable, Sequence

from awgbot.common.backoff import jitter

from .host.client import Flight
from .sched import TASK_PAUSE_S, Every, Job, JobError, Task, When, task_problem
from .schedlog import task_failed

log = logging.getLogger("awgbot.kernel.sched")


class Slot:
    """Такт в планировщике: один запуск за раз, разбуженный во время хода — ещё раз после него."""

    def __init__(self, job: Job, when: When) -> None:
        self.job: Final = job
        self.lock: Final = threading.Lock()
        self.running = False
        self.again = False
        self.started = float("-inf")             # момент последнего запуска (монотонный); не было — давно
        self.fails = 0                           # сбоев подряд: от него пауза повтора такта без расписания
        self.away = False                        # повтор после сбоя ждёт из-за пропажи службы хоста
        self.woken = False                       # ход поднят возвратом службы хоста: на этой ступени — уже был
        self.when: When = when                   # расписание, которое сейчас стоит
        # период при регистрации: пересчёт по настройке держит сдвиг той же доли периода
        self.every: Final = when.seconds if isinstance(when, Every) else 0


def wake_tasks(tasks: Iterable[Task]) -> None:
    """Побудки задач на остановку (`Task.wake`); отказ одной — строка журнала, остальные будятся."""
    for task in tasks:
        if task.wake is not None:
            try:
                task.wake()
            except Exception:                            # noqa: BLE001 — побудка одной задачи не держит остановку
                log.exception("задача %s: побудка на остановку не прошла", task.name)


class Tasks:
    """Долгие задачи процесса. `stop` — остановка процесса (общая с планировщиком), `flight` — начатая работа
    процесса, `role` — роль процесса (задача с `roles`, где её нет, не запускается; пусто — все), `monotonic` —
    часы, по которым судят, долго ли задача прожила."""

    def __init__(self, stop: threading.Event, flight: Flight, *, role: str, monotonic: Callable[[], float]) -> None:
        self._stop: Final = stop
        self._flight: Final = flight
        self._role: Final = role
        self._mono: Final = monotonic
        self._tasks: list[Task] = []

    def add(self, tasks: Sequence[Task]) -> None:
        for task in tasks:
            why = task_problem(task)
            if why is not None:
                raise JobError(f"задача {task.name!r}: {why}")
        self._tasks += list(tasks)

    def start(self) -> list[threading.Thread]:
        """Поток на каждую задачу своей роли; ответ — эти потоки (остановка их ждёт)."""
        threads: list[threading.Thread] = []
        for task in self._tasks:
            if task.roles and self._role and self._role not in task.roles:
                continue
            thread = threading.Thread(target=self._run, args=(task,), name=f"task:{task.name}", daemon=True)
            thread.start()
            threads.append(thread)
        return threads

    def wake(self) -> None:
        """Побудки на остановку — всем зарегистрированным задачам."""
        wake_tasks(self._tasks)

    def _run(self, task: Task) -> None:
        pause = float(TASK_PAUSE_S[0])
        away = False                                     # пропажа службы хоста уже сказана
        while not self._stop.is_set():
            began = self._mono()
            try:
                with self._flight.work():
                    task.run(self._stop)
                if self._stop.is_set():
                    return
                pause, away = self._pause(pause, began), False
                log.warning("задача %s вышла — перезапуск через %.0f с", task.name, pause)
            except Exception as e:                       # noqa: BLE001 — задача перезапускается
                away = away and self._mono() - began <= pause   # прожила дольше паузы: пропажа, если она, — новая
                pause = self._pause(pause, began)
                away = task_failed(task.name, e, pause, away)
            if self._stop.wait(jitter(pause, 0.3)):
                return
            pause = min(float(TASK_PAUSE_S[1]), pause * 2)

    def _pause(self, pause: float, began: float) -> float:
        """Задача проработала дольше верхней паузы — её выход не звено череды сбоев: пауза снова с нижней."""
        return float(TASK_PAUSE_S[0]) if self._mono() - began > TASK_PAUSE_S[1] else pause


__all__ = ["Slot", "Tasks", "wake_tasks"]
