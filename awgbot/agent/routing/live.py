"""live.py — маршрутизация: то, что живёт только в памяти процесса, и журнал.

Окно замеров, память зондов резерва и активного слота, кэш прочитанных списков,
счёт тактов и последний вердикт в базу не пишутся: писать их каждый такт незачем,
а после перезапуска они набираются заново. Память одна на экземпляр прежнего
слоя — её отдаёт сборка; модуль без сборки заводит свою.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("awgbot.services")             # журнал прежнего пакета маршрутизации — тот же


@dataclass
class Live:
    windows: dict[Any, list[bool]] = field(default_factory=dict)   # слот → последние замеры (хороший?)
    standby_next: dict[int, float] = field(default_factory=dict)   # слот резерва → когда следующий зонд
    standby_last: dict[int, str] = field(default_factory=dict)     # слот резерва → вердикт последнего зонда
    active_probe: dict[int, Any] = field(default_factory=dict)     # активный слот → улики по счётчикам линка
    cache_mem: dict[str, tuple[tuple[int, int, int], list[str]]] = field(default_factory=dict)
    tick: int | None = None                              # номер такта живости; None — тактов ещё не было
    last_verdict: str | None = None                      # вердикт активного прошлого такта
