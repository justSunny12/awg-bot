"""jobs.py — такт модуля health.

`health.measure` — период `monitor` (сдвиг — у ядра): замер, запись, серии и события одной
транзакцией. Только у сервера: на шлюзе тот же замер берёт такт монитора (`gw.mon.tick` — `taken` и `observed`),
чтобы не мерить одно железо дважды и не писать на карту памяти два раза за период.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.health.measure import Meter
from awgbot.agent.kernel.sched import Job, Period

MEASURE_JOB: Final = "health.measure"
ROLES: Final = frozenset({"server"})


def jobs(meter: Meter) -> tuple[Job, ...]:
    return (Job(MEASURE_JOB, Period("monitor"), meter.tick, roles=ROLES),)


__all__ = ["MEASURE_JOB", "jobs"]
