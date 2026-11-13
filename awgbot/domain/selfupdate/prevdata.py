"""prevdata.py — часть пакета selfupdate (см. __init__): уборка снимка данных
прежней версии по сроку (обе роли) — событие над тактом модуля своей
установки агента (`agent/updates/self/_apply.py`).

Обновление через версию совместимости снимает снимок данных; после фиксации
он держится 7 дней, и всё это время `awg-bot rollback` возвращает прежнюю
версию с её данными. Срок считает и снимок убирает установщик (`awg-bot
__prev_data_sweep` у службы хоста) — такт зовёт его раз в сутки. Убран —
администратору одно событие без звука: команды возврата больше нет.
Прочее (снимка нет, обновление не зафиксировано, срок не вышел, идёт
обновление) — молча. Не узнать — строка в журнал: следующий такт спросит снова.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.updates.self._apply import sweep
from awgbot.agent.updates.self._common import log

if TYPE_CHECKING:
    from awgbot.agent.kernel.events import Emitter

__all__ = ["log", "sweep_notes"]


def sweep_notes(events: "Emitter") -> list:
    """Такт уборки: снимок убран этим вызовом — событие в очередь `events` выпускает
    такт модуля. Ответ — прежней формы, пустой перечень: сказано событием. Отказ
    службы хоста гасится в такте (журнал)."""
    from awgbot.domain.services import agentports_updates_self
    sweep(agentports_updates_self.GITHUB, events)
    return []
