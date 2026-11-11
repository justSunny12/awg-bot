"""prevdata.py — часть пакета selfupdate (см. __init__): уборка снимка данных
прежней версии по сроку (обе роли).

Обновление через версию совместимости снимает снимок данных; после фиксации
он держится 7 дней, и всё это время `awg-bot rollback` возвращает прежнюю
версию с её данными. Срок считает и снимок убирает установщик (`awg-bot
__prev_data_sweep` у службы хоста) — такт зовёт его раз в сутки. Убран —
администратору одно уведомление без звука: команды возврата больше нет.
Прочее (снимка нет, обновление не зафиксировано, срок не вышел, идёт
обновление) — молча. Не узнать — строка в журнал: следующий такт спросит снова.
"""
from __future__ import annotations

import logging

from awgbot.common import config
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.selfupdate")


def sweep_notes() -> list:
    """Такт уборки: уведомления администратору — одно, если снимок убран этим
    вызовом, иначе пусто. Отказ службы хоста гасится здесь (журнал)."""
    from awgbot.domain.notices.updates import prev_data_dropped
    from awgbot.domain.services import Notification
    from awgbot.infra import updates
    try:
        got = updates.prev_sweep()
    except updates.UpdateError as e:
        log.warning("снимок данных прежней версии: уборка по сроку не прошла — повтор следующим тактом: %s", e)
        return []
    if got.state != "dropped":
        return []
    log.info("снимок данных прежней версии %s убран по сроку", got.version or "(версия не записана)")
    return [Notification(config.ADMIN_ID, prev_data_dropped(got.version), silent=True,
                         kind=ev.evt_softwareUpdate_prev_data_dropped)]
