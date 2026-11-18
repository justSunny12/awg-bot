"""jobs.py — такты модуля channels.telegram (только у сервера: пул нужен паре).

`channels.telegram.pool` — раз в минуту со сдвигом до 15 с решает сам, пора ли обновлять анонсы
(`tg_pool_hours` ± 40 %, только пока есть пара); будится `pool_refresh`. Ходит в сеть.
`channels.telegram.learn` — раз в минуту со сдвигом до 15 с выучивает адреса, стучавшиеся в порт
приёма, только пока зона обслуживает. Период и сдвиг — прежние: оба тела звал медленный такт резерва.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.channels.telegram._learn import Learn
from awgbot.agent.channels.telegram._pool import Pools
from awgbot.agent.channels.telegram.ops import POOL_JOB
from awgbot.agent.kernel.sched import Every, Job

LEARN_JOB: Final = "channels.telegram.learn"
EVERY_S: Final = 60
JITTER_S: Final = 15
SERVER: Final = frozenset({"server"})


def jobs(pools: Pools, learn: Learn) -> tuple[Job, ...]:
    return (Job(POOL_JOB, Every(EVERY_S), pools.tick, network=True, jitter=JITTER_S, roles=SERVER),
            Job(LEARN_JOB, Every(EVERY_S), learn.tick, jitter=JITTER_S, roles=SERVER))


__all__ = ["LEARN_JOB", "jobs"]
