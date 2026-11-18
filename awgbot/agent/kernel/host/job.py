"""job.py — общее ожидание задания службы хоста.

Операция службы хоста, запускающая долгую работу, отвечает `Started{job}`; итог — `job.wait`
(длинное чтение до срока) и чтение данных итога у владельца операции (`iface.define_result`,
`route.provision_result`, `lan.domain_result`). Срок ожидания называет вызывающий константой
договора своего модуля (`*_S` в `model.py`).
"""
from __future__ import annotations

import time
from typing import Final

from awgbot.core.job import api as job_api
from awgbot.core.job.model import WAIT_MAX, Job, Started

from .client import HostClient
from .errors import HostRefusal, HostRefused

SLACK_S: Final = 60                   # запас к сроку программ у службы хоста: снятие по сроку, шаг опроса


def _contract() -> type[job_api.Api]:
    """Договор модуля `job` службы хоста: протокол передаётся значением, а не литералом класса."""
    return job_api.Api


def wait(client: HostClient, started: Started, limit_s: int) -> Job:
    """Опрос `job.wait` до срока `limit_s` (с запасом на снятие по сроку у службы хоста).
    Задание кончилось — его `Job` (`Job.ran` — `Ran[JobHow]`). Срок вышел —
    `HostRefused(timeout)`: исход неизвестен, задание опросом не снимается. Отказ провода —
    `HostRefused` как есть."""
    jobs = client.of("job", _contract())          # обычное соединение: длинное держит долгая задача `peers`
    deadline = time.monotonic() + max(0, int(limit_s)) + SLACK_S
    while True:
        left = deadline - time.monotonic()
        got = jobs.wait(started.job, max(0, min(WAIT_MAX, int(left))))
        if got.ran is not None:
            return got
        if time.monotonic() >= deadline:
            raise HostRefused(HostRefusal(op="job.wait", code="timeout", why="job"))


__all__ = ["wait"]
