"""kernel.py — часть пакета scheduler (см. __init__): такты ядра агента в расписании роли.

Ядро агента называет свои такты само (`agent/kernel/sched.own_jobs`): ночные уборки журнала
действий, исходов действий под ключом повтора и очереди событий, и письмо по срочному событию,
которое никто не подтвердил. Сборка роли ставит их в свой планировщик через договор тактов
(`Sched`): одно правило сбоя, один запуск за раз, имена «kernel.<такт>». Так у сервера, гостевого
экземпляра и шлюза (с ботом и без) — один набор и одно место, а не по заданию в каждом
планировщике.
"""
from __future__ import annotations

from awgbot.agent.kernel import sched as ks
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.common import config

KERNEL_JOBS: tuple[str, ...] = ("kernel.actions_purge", "kernel.idem_purge", "kernel.events_escalate",
                                "kernel.events_purge")


def add_kernel_jobs(scheduler, services) -> ks.Sched:
    """Такты ядра агента `services.agent` — в планировщик роли; ответ — расписание тактов
    (счёт сбоев, запуск такта вне расписания)."""
    agent = services.agent
    sched = ks.Sched(scheduler)
    sched.add_all(ks.own_jobs(ActionLog(agent.kernel), DbIdem(agent.kernel), agent.events,
                              days=lambda: int(config.HISTORY_ACTION_LOG_DAYS)))
    return sched
