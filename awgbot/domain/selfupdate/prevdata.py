"""prevdata.py — часть пакета selfupdate (см. __init__): уборка снимка данных
прежней версии по сроку (обе роли) — уведомление над тактом модуля своей
установки агента (`agent/updates/self/_apply.py`).

Обновление через версию совместимости снимает снимок данных; после фиксации
он держится 7 дней, и всё это время `awg-bot rollback` возвращает прежнюю
версию с её данными. Срок считает и снимок убирает установщик (`awg-bot
__prev_data_sweep` у службы хоста) — такт зовёт его раз в сутки. Убран —
администратору одно уведомление без звука: команды возврата больше нет.
Прочее (снимка нет, обновление не зафиксировано, срок не вышел, идёт
обновление) — молча. Не узнать — строка в журнал: следующий такт спросит снова.
"""
from __future__ import annotations

from awgbot.agent.updates.self._apply import sweep
from awgbot.agent.updates.self._common import log
from awgbot.common import config
from awgbot.proto import events as ev

__all__ = ["log", "sweep_notes"]


def sweep_notes() -> list:
    """Такт уборки: уведомления администратору — одно, если снимок убран этим
    вызовом, иначе пусто. Отказ службы хоста гасится в такте (журнал)."""
    from awgbot.domain.notices.updates import prev_data_dropped
    from awgbot.domain.services import Notification, agentports_updates_self
    got = sweep(agentports_updates_self.GITHUB)
    if not got.dropped:
        return []
    return [Notification(config.ADMIN_ID, prev_data_dropped(got.version), silent=True,
                         kind=ev.evt_softwareUpdate_prev_data_dropped)]
