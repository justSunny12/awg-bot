"""Стенд модуля здоровья хоста агента: пустая база ядра с таблицами состояния и
служб (исходы и журнал действий провода), часы под рукой теста, подставные
служба AWG, замер ресурсов и настройки.

Служба помнит, сколько раз её спрашивали и перезапускали; отказ перезапуска
задаётся текстом. Замер отдаёт то, что положил тест.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from awgbot.agent.health.ops import Conf, Health, Ports, Refused
from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel

T0 = datetime(2026, 11, 11, 12, 0, 0, tzinfo=STORE_TZ)


class Service:
    def __init__(self) -> None:
        self.alive = True
        self.pending = False
        self.asked = 0
        self.restarts = 0
        self.refuse = ""                           # текст отказа перезапуска; пусто — удался

    def responding(self) -> bool:
        self.asked += 1
        return self.alive

    def restart_pending(self) -> bool:
        return self.pending

    def restart(self) -> None:
        if self.refuse:
            raise Refused(self.refuse)
        self.restarts += 1


class Meter:
    def __init__(self) -> None:
        self.snap: dict[str, Any] = {"cpu": 12.4, "ram": 40.0, "disk": 55.6, "ram_free_mb": 100, "disks": []}

    def collect(self) -> Mapping[str, object]:
        return dict(self.snap)


class Stand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
        self.at = T0
        self.service = Service()
        self.meter = Meter()
        self.conf = Conf(streak=3, down_minutes=5)
        self.clock = Clock(now=lambda: self.at)
        self.kinds: list[str] = []
        self.kernel.on_commit(self.kinds.append)
        self.health = Health(self.kernel, clock=self.clock,
                             ports=Ports(service=self.service, metrics=self.meter, conf=lambda: self.conf))

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def set(self, **conf: Any) -> None:
        self.conf = replace(self.conf, **conf)

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def plant(self, key: str, value: str) -> None:
        with self.kernel.tx():
            state.put(self.kernel.conn(), key, value)

    def close(self) -> None:
        self.kernel.close()
