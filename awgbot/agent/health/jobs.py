"""jobs.py — такт модуля health.

`health.measure` — период `monitor` (сдвиг — у ядра): замер, запись, серии и события одной
транзакцией. Только сервер и шлюз: гостевой экземпляр мерит свою зону лишь по кнопке, тревоги
ресурсов хоста второго сервера говорит сам этот сервер.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.health.measure import Meter
from awgbot.agent.kernel.sched import Job, Period

MEASURE_JOB: Final = "health.measure"
ROLES: Final = frozenset({"server", "gateway"})


def jobs(meter: Meter) -> tuple[Job, ...]:
    return (Job(MEASURE_JOB, Period("monitor"), meter.tick, roles=ROLES),)


__all__ = ["MEASURE_JOB", "jobs"]
