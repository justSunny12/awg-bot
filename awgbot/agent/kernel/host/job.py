"""job.py — общее ожидание задания службы хоста.

Операция службы хоста, запускающая долгую работу, отвечает `Started{job}`; итог — `job.wait`
(длинное чтение до срока) и чтение данных итога у владельца операции (`iface.define_result`,
`route.provision_result`, `lan.domain_result`). Срок ожидания называет вызывающий константой
договора своего модуля (`*_S` в `model.py`).
"""
from __future__ import annotations

from awgbot.core.job.model import Job, Started

from .client import HostClient


def wait(client: HostClient, started: Started, limit_s: int) -> Job:
    """Опрос `job.wait` до срока `limit_s` (с запасом на снятие по сроку у службы хоста).
    Задание кончилось — его `Job` (`Job.ran` — `Ran[JobHow]`). Срок вышел —
    `HostRefused(timeout)`: исход неизвестен, задание опросом не снимается. Отказ провода —
    `HostRefused` как есть."""
    ...


__all__ = ["wait"]
