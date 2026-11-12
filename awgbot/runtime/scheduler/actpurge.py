"""actpurge.py — часть пакета scheduler (см. __init__): суточная уборка журнала
действий и исходов действий под ключом повтора на шлюзе.

Пишет их сокет агента шлюза (команды терминала `ask`, `repair`, `call`). У
сервера AWG та же уборка идёт в его задании `purge_history`; у шлюза истории
пользователей нет, поэтому задание своё. В сеть не ходит — джиттера нет. Срок
журнала — `history.action_log_days`, как у сервера. Каждая уборка — сама по
себе: сбой одной не оставляет без уборки вторую. Пропущенный такт не
догоняется: сутки сверх срока ничего не стоят.
"""
from __future__ import annotations

import asyncio

from apscheduler.triggers.cron import CronTrigger

from awgbot.common import config

from .common import log

PURGE_AT = (3, 20)             # час и минута по поясу бота


def purge(services) -> None:
    """Уборки служб ядра над базой агента шлюза (зовётся в потоке)."""
    from awgbot.agent.kernel.actlog import ActionLog
    from awgbot.agent.kernel.idem import DbIdem
    kernel = services.agent.kernel
    steps = (("журнал действий", lambda: ActionLog(kernel).purge(int(config.HISTORY_ACTION_LOG_DAYS))),
             ("исходы действий", lambda: DbIdem(kernel).purge()),
             ("очередь событий", lambda: services.agent.events.purge()))
    for what, step in steps:
        try:
            step()
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_actions_purge: %s: %s", what, e)


def add_actions_purge(scheduler, services) -> None:
    """Суточная уборка (задание `gw_actions_purge`)."""
    async def job_actions_purge():
        await asyncio.to_thread(purge, services)

    hour, minute = PURGE_AT
    scheduler.add_job(job_actions_purge, CronTrigger(hour=hour, minute=minute, timezone=config.TZ),
                      id="gw_actions_purge", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_CRON_SECONDS)
