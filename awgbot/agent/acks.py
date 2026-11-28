"""acks.py — подписка действий «после доставки» собранной роли на очередь событий.

Знаний о внутренностях модулей здесь нет: действия объявляет модуль-владелец события в `ACKS`
своего `events.py`, сборка отдаёт их полем `Built.acks`, имя — «<модуль>.<действие>».
"""
from __future__ import annotations

from awgbot.agent.kernel.events import Events
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.roles import Assembled
from awgbot.proto import events_load


def wire(queue: Events, built: Assembled) -> None:
    """Для каждого модуля роли и каждого его действия — `queue.on_ack(name, ack)`. Имя не
    «<модуль>.<действие>» своего модуля, имя, которого не называет ни одна запись каталога
    модуля (`after_ack`/`after_fail`), и запись каталога, чьё действие не объявлено, —
    `AssemblyError`. Каталог — тот, по которому сверяется сама очередь (`queue.records()`): им она
    принимает подписку и выпускает события."""
    declared: set[str] = set()
    for module in built.modules:
        for name, ack in module.acks.items():
            if name.rpartition(".")[0] != module.name:
                raise AssemblyError(f"действие после доставки {name!r} — не модуля {module.name}")
            queue.on_ack(name, ack)                      # имя вне каталога очередь отвергает сама
            declared.add(name)
    # Обратная сторона: событие модуля роли, чьё действие никто не подписал, доставлялось бы без него
    # молча — подтверждение принято, а то, что должно было случиться после доставки, не случилось.
    names = {module.name for module in built.modules}
    for kind, record in queue.records().items():
        if events_load.module_of(record.owner) not in names:
            continue
        for variant in ("", *record.variants):
            resolved = record.resolved(variant)
            for name in (resolved.after_ack, resolved.after_fail):
                if name and name not in declared:
                    raise AssemblyError(f"событие {kind}: действие после доставки {name!r} модулем не объявлено")


__all__ = ["wire"]
