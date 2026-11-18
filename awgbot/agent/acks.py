"""acks.py — подписка действий «после доставки» собранной роли на очередь событий.

Знаний о внутренностях модулей здесь нет: действия объявляет модуль-владелец события в `ACKS`
своего `events.py`, сборка отдаёт их полем `Built.acks`, имя — «<модуль>.<действие>».
"""
from __future__ import annotations

from awgbot.agent.kernel.events import Events
from awgbot.agent.roles import Assembled


def wire(queue: Events, built: Assembled) -> None:
    """Для каждого модуля роли и каждого его действия — `queue.on_ack(name, ack)`. Имя не
    «<модуль>.<действие>» своего модуля, имя, которого не называет ни одна запись каталога
    модуля (`after_ack`/`after_fail`), и запись каталога, чьё действие не объявлено, —
    `AssemblyError`."""
    ...


__all__ = ["wire"]
