"""corejob.py — задание службы хоста глазами фасада: начать, переждать занятое, дождаться итога.

Работа дольше класса операции идёт у core заданием: вызов отвечает номером, итог
читается опросом `job.wait` (факта `job.done` у агента пока нет). Здесь — общая
часть ожидания; слова для человека и разбор итога — у фасада.

Задание опросом не снимается: срок опроса вышел — исход неизвестен, фасад так и
говорит. Идёт задание того же вида (`busy{why: job}`) — фасад решает, ждать ли:
прежде два прогона одного скрипта шли рядом, теперь второй дожидается первого.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from awgbot.common import config
from awgbot.proto.errors import RemoteError

POLL_S = 50                      # один опрос задания (предел `job.wait`)
SLACK_S = 60                     # запас к сроку программ у core: снятие по сроку, шаг опроса
BUSY_STEP_S = 3.0                # шаг повторной просьбы, пока идёт задание того же вида


def run(start: Callable[[], Any], *, limit: float, busy_wait: float = 0.0) -> Any:
    """Начать задание (`start` отвечает `Started`) и дождаться итога (`Job`) не
    дольше `limit` — суммы сроков программ у core — с запасом; `None` — не
    дождались. `busy_wait` — столько пережидать идущее задание того же вида,
    прежде чем отдать отказ «занято». Отказ core — `RemoteError` как есть.
    Гостевой экземпляр к службе хоста не ходит — отказ до клиента."""
    if config.GUEST:
        raise RemoteError("denied", {"why": "guest"}, via="core")
    from awgbot.infra import coreclient
    started = _start(start, busy_wait)
    deadline = time.monotonic() + limit + SLACK_S
    while True:
        job = coreclient.job().wait(started.job, POLL_S)
        if job.done:
            return job
        if time.monotonic() >= deadline:
            return None


def _start(start: Callable[[], Any], busy_wait: float) -> Any:
    deadline = time.monotonic() + busy_wait
    while True:
        try:
            return start()
        except RemoteError as e:
            if (e.name, e.data.get("why")) != ("busy", "job") or time.monotonic() + BUSY_STEP_S > deadline:
                raise
        time.sleep(BUSY_STEP_S)
