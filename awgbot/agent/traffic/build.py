"""build.py — сборка модуля traffic (сервер и гостевой экземпляр).

    links: Bind[traffic_api.Links] = Bind("traffic.links")
    replica: Bind[traffic_api.Replica] = Bind("traffic.replica")
    traffic = traffic_build.build(base, host=traffic_core.Core(host), users=users.api, devices=devices.api,
                                  peers=peers.api, health=health.api, blocks=blocks.api, links=links,
                                  replica=replica)
    …
    links.put(routing_serves.Links(routing.api))                  # порт `traffic.Links`
    replica.put(reserve_serves.Replica(reserve.api))              # роль без пары — traffic_serves.NoReplica()
    # исполнения портов нижних (перечни мест — у `devices`, `users`, в порядке слоёв):
    #   devices.Lifecycle — traffic_serves.Lifecycle(traffic.api)
    #   users.Dependents  — traffic_serves.Dependents(traffic.api)

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу
  `_host.Host`: `acct_get`, `acct_put`);
- `users` — `get`, `owners`, `person`; `devices` — `wire`, `pair`, `of_profile`, `held`, `all`, `owners`;
  `peers` — `ifaces`, `show`; `health` — `boot`; `blocks` — `device_put`, `profile_put`;
- `links`, `replica` — места своих портов (берутся при вызове: в опросе, сбросах, правке счётчиков);
- `monotonic` — монотонные часы памяти справки `live` (свежее чтение не чаще 30 с); тестам — свои.
Исполнения портов нижних (`serves.Lifecycle`, `serves.Dependents`) строятся над `Built.api` этой
сборки — над чужим объектом отказ сборки (`AssemblyError`).

Из `base`: ядро (таблицы `store/schema.py`, состояние `st_traffic`), часы (моменты, календарь сброса —
в поясе показа `base.conf.tz()`), настройки `model.SETTINGS`, выпуск событий `events.EMITS`.

Модуль объявляет ядру: такты `traffic.poll`, `traffic.month`, `traffic.month_catchup` (`jobs.py`);
проверку владельца ключа добавки `limits.traffic_bonus_gb` (`Built.setting_checks`: слово ввода →
значение для файла, не разобрано — `failed{bonus}`). Шагов старта, замечаний и действий «после
доставки» нет.
"""
from __future__ import annotations

import time
from typing import Callable

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.agent.peers import api as peers_api
from awgbot.agent.traffic import _bonus
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic._host import Host
from awgbot.agent.traffic.api import Api, Links, Replica
from awgbot.agent.traffic.events import ONCE
from awgbot.agent.traffic.jobs import jobs
from awgbot.agent.traffic.model import BONUS_SETTING
from awgbot.agent.traffic.ops import Traffic
from awgbot.agent.traffic.store import MODULE, Store
from awgbot.agent.users import api as users_api

NAME = MODULE


def build(base: Base, *, host: Host, users: users_api.Api, devices: devices_api.Api, peers: peers_api.Ifaces,
          health: health_api.Api, blocks: blocks_api.Api, links: Bind[Links], replica: Bind[Replica],
          monotonic: Callable[[], float] = time.monotonic) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, strict=base.strict), clock=base.clock, conf=base.conf, events=base.events,
              host=host, users=users, devices=devices, peers=peers, health=health, blocks=blocks, links=links,
              replica=replica, monotonic=monotonic)
    ops = Traffic(ctx)
    return Built[Api](NAME, Api, ops,
                      jobs=jobs(base.conf, poll=ops._poll_tick, month=ops._month_tick, catchup=ops._catchup_tick),
                      once=ONCE, setting_checks={BONUS_SETTING.key: _bonus.check})


__all__ = ["NAME", "build"]
