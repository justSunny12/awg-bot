"""eventsmail.py — часть пакета scheduler (см. __init__): письмо по срочному
событию, которое никто не подтвердил.

Событие с эскалацией в каталоге (`escalate = "mail:15m"`) ждёт в очереди
подтверждения интерфейса. Не подтвердил никто за срок — очередь отдаёт его
почтальону (`events.escalate`): канал мог молчать, а человек — не видеть чат.
Такт только будит очередь: сроки, отметку «письмо ушло» и повтор неушедшего
письма решает она. Письмо — сеть, но такт к ней не привязан: он ходит в базу,
а письмо шлёт только при вышедшем сроке; джиттер — чтобы такты установок не
шли в одну секунду.
"""
from __future__ import annotations

import asyncio

from apscheduler.triggers.interval import IntervalTrigger

from awgbot.common import config

from .common import log

TICK_SECONDS = 60
JOB_ID = "events_escalate"


def add_events_escalate(scheduler, services) -> None:
    """Такт писем по неподтверждённым срочным событиям (задание `events_escalate`)."""
    async def job_events_escalate():
        try:
            sent = await asyncio.to_thread(services.agent.events.escalate)
        except Exception as e:                           # noqa: BLE001 — такт не роняет планировщик
            log.warning("%s: %s", JOB_ID, e)
            return
        if sent:
            log.info("%s: писем по неподтверждённым событиям — %d", JOB_ID, sent)

    scheduler.add_job(job_events_escalate, IntervalTrigger(seconds=TICK_SECONDS, jitter=10, timezone=config.TZ),
                      id=JOB_ID, max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
