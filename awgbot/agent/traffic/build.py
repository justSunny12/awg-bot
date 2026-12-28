"""build.py — сборка модуля traffic (сервер).

    links: Bind[traffic_needs.Links] = Bind("traffic.links")
    traffic = traffic_build.build(base, host=traffic_core.Core(host), users=users.api, devices=devices.api,
                                  peers=peers.api, health=health.api, blocks=blocks.api, links=links)
    …
    links.put(routing_serves.Links(routing.api))                  # порт `traffic.Links`
    # исполнения портов нижних (перечни мест — у `devices`, `users`, в порядке слоёв):
    #   devices.Lifecycle — traffic_serves.Lifecycle(traffic.api)
    #   users.Dependents  — traffic_serves.Dependents(traffic.api)

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу
  `_host.Host`: `acct_get`, `acct_put`);
- `users` — `get`, `owners`, `person`, `service`; `devices` — `wire`, `pair`, `of_profile`, `held`, `all`, `owners`;
  `peers` — `iface_names`, `show`; `health` — `boot`; `blocks` — `device_put`, `profile_put`;
- `links` — место своего порта (берётся при вызове: в опросе);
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

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.agent.peers import api as peers_api
from awgbot.agent.traffic import _merge
from awgbot.agent.traffic import _bonus
from awgbot.agent.traffic._ctx import Ctx
from awgbot.agent.traffic._host import Host
from awgbot.agent.traffic.api import Api
from awgbot.agent.traffic.needs import Links
from awgbot.agent.traffic.events import ONCE
from awgbot.agent.traffic.jobs import jobs
from awgbot.agent.traffic.model import BONUS_SETTING
from awgbot.agent.traffic.ops import Traffic
from awgbot.agent.traffic.store import MODULE, Store
from awgbot.agent.users import api as users_api

NAME = MODULE


def build(base: Base, *, host: Host, users: users_api.Api, devices: devices_api.Api, peers: peers_api.Ifaces,
          health: health_api.Api, blocks: blocks_api.Api, links: Bind[Links]) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, strict=base.strict), clock=base.clock, conf=base.conf, events=base.events,
              host=host, users=users, devices=devices, peers=peers, health=health, blocks=blocks, links=links)
    ops = Traffic(ctx)
    return Built[Api](NAME, Api, ops,
                      jobs=jobs(base.conf, poll=ops._poll_tick, month=ops._month_tick, catchup=ops._catchup_tick),
                      once=ONCE, setting_checks={BONUS_SETTING.key: _bonus.check},
                      merge={"first": lambda m: _merge.early(ctx.store, m), "main": lambda m: _merge.step(ctx.store, m)})


__all__ = ["NAME", "build"]
