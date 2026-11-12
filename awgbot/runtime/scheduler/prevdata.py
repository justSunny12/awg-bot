"""prevdata.py — часть пакета scheduler (см. __init__): суточный такт уборки
снимка данных прежней версии по сроку.

Раз в сутки в 05:15 по поясу бота плюс до PREV_SWEEP_JITTER секунд (джиттер
APScheduler — только вперёд): служба хоста убирает снимок, чей срок вышел;
убран — администратору одно уведомление без звука (domain/selfupdate/prevdata).
Один и тот же у сервера AWG и у шлюза; у гостевого экземпляра его нет —
обновлением хоста резерва он не управляет. Пропущенный такт не догоняется:
сутки хранения сверх срока ничего не стоят.
"""
from __future__ import annotations

import asyncio

from apscheduler.triggers.cron import CronTrigger

from awgbot.common import config
from awgbot.runtime import scheduler as pkg          # подменяемое тестами — через пакет

from .common import log

PREV_SWEEP_JITTER = 1800       # до получаса после 05:15


def add_prev_sweep(scheduler, bot, *, send=None) -> None:
    """Суточный такт уборки снимка данных (задание `prev_data_sweep`). `send(notes)` —
    доставка шлюза без бота; не названа — ботом `bot`."""
    async def job_prev_sweep():
        try:
            from awgbot.domain.selfupdate import prevdata
            notes = await asyncio.to_thread(prevdata.sweep_notes)
            if send is not None:
                await send(notes)
            else:
                await pkg.send_notifications(bot, notes)
        except Exception as e:                           # noqa: BLE001
            log.warning("prev_data_sweep: %s", e)

    scheduler.add_job(job_prev_sweep, CronTrigger(hour=5, minute=15, jitter=PREV_SWEEP_JITTER, timezone=config.TZ),
                      id="prev_data_sweep", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_CRON_SECONDS)
