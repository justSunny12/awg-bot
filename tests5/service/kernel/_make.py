"""Исполнения объектов ядра, которые модулям видны только протоколом, — в одном месте для тестов ядра.

Очередь событий (`events.Events`), планировщик (`sched.Sched`) и настройки процесса (`conf.Conf` +
`conf.Table`) модулям даны протоколами; создаёт их вход процесса классами ядра: `events.Queue`,
`schedrun.Scheduler`, `conf.Files`. Что вход процесса называет им сверх конструктора (порядок слоёв
и владельцев ключей планировщику, объявления настройкам), здесь передаётся теми же вызовами.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Declared, Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Queue
from awgbot.agent.kernel.sched import Engine
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.proto.events_load import Catalog


def queue(kernel: Kernel, clock: Clock, *, strict: bool = True, catalog: Catalog | None = None,
          owner: str = "") -> Queue:
    """Очередь событий процесса над ядром; `catalog` — разобранный каталог теста (`events_load.parse_all`)."""
    return Queue(kernel, clock=clock, strict=strict, catalog=catalog, owner=owner)


def sched(engine: Engine, conf: Any, *, order: Sequence[str], key_owners: Mapping[str, str] | None = None,
          role: str = "", monotonic: Callable[[], float] = time.monotonic,
          clock: Clock | None = None, zone: Declared[str] | None = None) -> Scheduler:
    """Планировщик над исполнителем расписания; `order` — порядок слоёв роли (для правила `wake`),
    `key_owners` — ключ настройки → модуль-владелец (правка ключа будит такты владельца), `clock` — часы
    ядра (по ним момент, который вернул ход, переводится в срок), `zone` — объявление пояса показа."""
    s = Scheduler(engine, conf, role=role, monotonic=monotonic, clock=clock, zone=zone)
    s.layers(order)
    if key_owners:
        s.key_owners(key_owners)
    return s


def conf(root: Path, declared: Sequence[Declared[object]]) -> Files:
    """Настройки процесса (`Conf` и `Table` — один объект) над каталогом части с объявлениями роли."""
    files = Files(root)
    files.declare(declared)
    return files


__all__ = ["conf", "queue", "sched"]
