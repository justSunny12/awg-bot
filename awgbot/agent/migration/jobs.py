"""jobs.py — такты модуля migration.

- `migration.watch` — раз в `app.scheduler.migration_watch_seconds` (умолчание 20 с, сдвиг — 30 % периода,
  взятого при сборке), будится коммитом `traffic` (и счётчиками: отметки связи пишет опрос); такт-решение: первое
  рукопожатие двойника,
  «устройство переехало», готовность состава — один раз;
- `migration.restart` — расписания нет: назначает его завершение (`Timer.after(RESTART_AFTER_S)`), повтор после
  непринятого приказа — так же; не исполнен до перезапуска процесса — шаг старта `migration.after_restart`
  делает своё (любой старт после завершения и есть перезапуск);
- `migration.prepare` — один раз через `PREPARE_AFTER_S` после старта процесса: ядро ждёт переезда, а второго
  интерфейса нет — сверить начатый подъём и поднять интерфейс; пока есть что досверить — снова через
  `PREPARE_AGAIN_S` (момент возвращает сам такт), будит его и отказ кнопки, оставивший имя занятым. Действует над
  хостом (`acts="host"`).
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.sched import Every, Job, OnDemand, OnStart, When
from awgbot.agent.migration.model import PREPARE_AFTER_S, WATCH_S
from awgbot.proto.types import Moment

WATCH_JOB: Final = "migration.watch"
RESTART_JOB: Final = "migration.restart"
PREPARE_JOB: Final = "migration.prepare"
JITTER_SHARE: Final = 0.3


def _run(fn: Callable[[], None]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        fn()
        return None
    return run


def jobs(conf: Conf, *, watch: Callable[[], None], restart: Callable[[], None],
         prepare: Callable[[], Moment | None]) -> tuple[Job, ...]:
    def watch_when() -> When:
        return Every(max(1, int(conf.get(WATCH_S))))

    period = max(1, int(conf.get(WATCH_S)))
    return (Job(WATCH_JOB, watch_when, _run(watch), jitter=int(period * JITTER_SHARE), rethink=(WATCH_S,),
                wake=("traffic",), wake_counters=True, acts="decision"),
            Job(RESTART_JOB, OnDemand(), _run(restart)),
            Job(PREPARE_JOB, OnStart(PREPARE_AFTER_S), prepare, acts="host"))


__all__ = ["PREPARE_JOB", "RESTART_JOB", "WATCH_JOB", "jobs"]
