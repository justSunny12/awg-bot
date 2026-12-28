"""build.py — сборка модуля health.

    health = health_build.build(base, host=health_core.Core(host))

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу
  `_host.Host`);
- `sleep` — пауза окна замера процессора (`measure.WINDOW_S`) в `measure` и в первом такте процесса;
  тестам — своя, без настоящего ожидания;
- `hostname` — имя машины для замера ресурсов (`Resources.hostname`), спрашивается каждым замером;
  тестам — своё;
- `period` — период такта, который мерит ресурсы, с: по нему судится свежесть замера (`Resources.fresh`). Не назван —
  период `monitor` (сервер); шлюзу роль даёт период такта монитора: мерит он;

Модуль объявляет ядру: такт `health.measure` (период `monitor`, только сервер; на шлюзе замер берёт такт
`gw.mon.tick` операциями `taken` и `observed`), шаг старта
`health.boot_seen` (после подъёма сокета), замечания при запуске `parts_autostart` (обе роли, место строки —
`starts.PARTS_AUTOSTART_RANK`) и `disk_low` (сервер, `starts.DISK_LOW_RANK`), действия «после доставки»
`health.resource_armed` / `_disarmed`. Портов не объявляет и не исполняет.

Загрузка процессора в такте — разница тиков с прошлым тактом этого же объекта: база живёт в памяти
процесса, первый такт берёт два чтения с окном и серий не двигает. Служба хоста не ответила такту —
строка журнала, замер не пишется, серии стоят; сбоем такта это не считается.
"""
from __future__ import annotations

import socket
import time
from functools import partial
from typing import Callable

from awgbot.agent.health import events as health_events
from awgbot.agent.health import starts
from awgbot.agent.health._host import Host
from awgbot.agent.health.api import Api
from awgbot.agent.health.jobs import jobs
from awgbot.agent.health.measure import Meter
from awgbot.agent.health.ops import Health
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.wiring import Base, Built, Remark, Start

NAME = "health"


def build(base: Base, *, host: Host, sleep: Callable[[float], None] = time.sleep,
          hostname: Callable[[], str] = socket.gethostname,
          period: Callable[[], int] | None = None) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    meter = Meter(store=store, host=host, conf=base.conf, clock=base.clock, events=base.events, role=base.role,
                  sleep=sleep, hostname=hostname)
    ops = Health(store=store, host=host, conf=base.conf, meter=meter, clock=base.clock,
                 period=period if period is not None else base.timer.monitor_s)

    def boot_seen() -> None:
        starts.boot_seen(ops.boot(), store, base.events, base.role)

    def remarks() -> tuple[Remark, ...]:
        # место под данными — забота сервера (база, копии); шлюз о нём не говорит
        return starts.parts_autostart(host, base.role) + (starts.disk_low(host) if base.role == "server" else ())

    return Built[Api](NAME, Api, ops, jobs=jobs(meter),
                      starts=(Start("health.boot_seen", boot_seen, after_listen=True),),
                      remarks=remarks, sift=partial(starts.sift, store), acks=health_events.acks(store))


__all__ = ["NAME", "build"]
