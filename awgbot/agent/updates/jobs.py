"""jobs.py — такты модуля updates.

- `updates.check` — по `updates.poll_schedule` (раз в сутки, по понедельникам, первого числа) в `poll_hour`:
  `poll_minute`, сдвиг до получаса (строго периодический запрос выглядит маячком), такт-действие: список с GitHub,
  цель, «доступна» один раз на версию; только сервер: обновление шлюза ведёт сервер (набор, догон), а свежий
  список выпусков шлюз берёт сам в момент его команды (`gw.upd` перед каждой ступенью) — плановая проверка и
  «доступна» на шлюзе ничего не кормят;
- `updates.check_start` — один раз после старта, сдвиг до 30 с: то же, если уведомления не заглушены и с прошлого
  похода этой версии прошёл интервал расписания (служба, перезапускающаяся часто, не стучит на каждом старте);
  только сервер;
- `updates.fleet` — раз в 30 с со сдвигом до 10 с, первый — на старте (ход и откат продолжаются с записанного,
  не дожидаясь периода), будится коммитом `slots` и своими просьбами (кнопка, слово
  шлюза); такт-действие; возвращает ближайший срок, который видит сам; только сервер;
- `updates.prev_sweep` — каждый день в 05:15 со сдвигом до получаса: уборка снимка данных прежней версии.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.sched import Daily, Every, Job, Monthly, OnStart, Weekly, When
from awgbot.agent.updates.model import POLL_HOUR, POLL_MINUTE, POLL_SCHEDULE
from awgbot.proto.types import Moment

CHECK_JOB: Final = "updates.check"
CHECK_START_JOB: Final = "updates.check_start"
FLEET_JOB: Final = "updates.fleet"
PREV_SWEEP_JOB: Final = "updates.prev_sweep"
CHECK_JITTER_S: Final = 1800
START_JITTER_S: Final = 30
FLEET_EVERY_S: Final = 30
FLEET_JITTER_S: Final = 10
_BOTH: Final = frozenset({"server", "gateway"})
_SERVER: Final = frozenset({"server"})


def _none(fn: Callable[[], object]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        fn()
        return None
    return run


def jobs(conf: Conf, *, check: Callable[[], None], check_start: Callable[[], None],
         fleet: Callable[[], Moment | None], prev_sweep: Callable[[], None]) -> tuple[Job, ...]:
    def check_when() -> When:
        hour, minute = int(conf.get(POLL_HOUR)), int(conf.get(POLL_MINUTE))
        sch = str(conf.get(POLL_SCHEDULE)).lower()
        if sch == "week":
            return Weekly(0, hour, minute)
        if sch == "month":
            return Monthly(1, hour, minute)
        return Daily(hour, minute)

    return (Job(CHECK_JOB, check_when, _none(check), network=True, jitter=CHECK_JITTER_S,
                rethink=(POLL_SCHEDULE, POLL_HOUR, POLL_MINUTE), acts="host", roles=_SERVER),
            Job(CHECK_START_JOB, OnStart(), _none(check_start), network=True, jitter=START_JITTER_S, acts="host",
                roles=_SERVER),
            Job(FLEET_JOB, Every(FLEET_EVERY_S), fleet, jitter=FLEET_JITTER_S, wake=("slots",), at_start=True,
                acts="host", roles=_SERVER),
            Job(PREV_SWEEP_JOB, Daily(5, 15), _none(prev_sweep), jitter=CHECK_JITTER_S, roles=_BOTH))


__all__ = ["CHECK_JOB", "CHECK_START_JOB", "FLEET_JOB", "PREV_SWEEP_JOB", "jobs"]
