"""Обвязка тестов модулей агента — только над договором ядра (`awgbot/agent/kernel/**`).

Части (каждая — свой файл, см. `README.md` рядом):
- `clock` — подставные часы: время идёт по слову теста;
- `neighbour` — подставной сосед по протоколу договора (`fake`);
- `host` — подставная служба хоста по договорам `awgbot/core/**` (`FakeHost`);
- `events` — сбор выпущенных событий и сигналов, сверка с каталогом (`EventLog`);
- `conf` — настройки модуля из словаря теста (`DictConf`);
- `sched` — планировщик, чьи такты исполняет тест (`ManualSched`);
- `db` — временная база схемой ядра, объявление модуля по форме пакета;
- `stand` — модуль, поднятый своей сборкой поверх всего этого;
- `release` — свой выпуск поставки на время теста (`release_as`).
"""
from __future__ import annotations

from .clock import T0, FakeClock
from .conf import DictConf
from .db import kernel_db, module_def
from .events import Catalog, Emitted, EventLog, Signalled, owner_of
from .host import FakeHost, refused
from .neighbour import Fake, fake
from .release import release_as
from .sched import ManualSched
from .script import Call, Unprogrammed
from .stand import Stand, bound, plugged, stand, unbound

__all__ = ["Call", "Catalog", "DictConf", "Emitted", "EventLog", "Fake", "FakeClock", "FakeHost", "ManualSched",
           "Signalled", "Stand", "T0", "Unprogrammed", "bound", "fake", "kernel_db", "module_def", "owner_of",
           "plugged", "refused", "release_as", "stand", "unbound"]
