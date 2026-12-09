"""job.py — общее ожидание задания службы хоста.

Операция службы хоста, запускающая долгую работу, отвечает `Started{job}`; итог — `job.wait`
(длинное чтение до срока) и чтение данных итога у владельца операции (`iface.define_result`,
`route.provision_result`, `lan.domain_result`). Срок ожидания называет вызывающий константой
договора своего модуля (`*_S` в `model.py`).
"""
from __future__ import annotations

import time
from typing import Callable, Final

from awgbot.core.job import api as job_api
from awgbot.core.job.model import WAIT_MAX, JobHow, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import HostRefusal

from .client import HostClient
from .errors import HostRefused

SLACK_S: Final = 60                   # запас к сроку программ у службы хоста: снятие по сроку, шаг опроса


def wait(client: HostClient, started: Started, limit_s: int, *,
         monotonic: Callable[[], float] = time.monotonic) -> Ran[JobHow]:
    """Опрос `job.wait` до срока `limit_s` (с запасом на снятие по сроку у службы хоста).
    Задание кончилось — его исход. Срок вышел —
    `HostRefused(timeout)`: исход неизвестен, задание опросом не снимается. Отказ провода —
    `HostRefused` как есть. `monotonic` — часы срока (тестам — свои: ждать срок по настоящим часам
    незачем)."""
    jobs = client.of("job", job_api.Api)          # обычное соединение: длинное держит долгая задача `peers`
    deadline = monotonic() + max(0, int(limit_s)) + SLACK_S
    while True:
        left = deadline - monotonic()
        got = jobs.wait(started.job, max(0, min(WAIT_MAX, int(left))))
        if got.ran is not None:
            return got.ran
        if monotonic() >= deadline:
            raise HostRefused(HostRefusal(op="job.wait", code="timeout", why="job"))


__all__ = ["wait"]
