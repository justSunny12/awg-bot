"""build.py — сборка модуля migration (сервер и гостевой экземпляр).

    mig_hold: Bind[migration_api.Hold] = Bind("migration.hold")
    mig_restarts: Bind[migration_api.Restarts] = Bind("migration.restarts")
    migration = migration_build.build(base, host=migration_host.Core(host), hold=mig_hold, restarts=mig_restarts,
                                      peers=peers.api, devices=devices.api, users=users.api, traffic=traffic.api,
                                      resolver=resolver.api, configs=configs.api, slots=slots.api,
                                      identity=identity.api, health=health.api)
    …
    mig_hold.put(reserve_serves.MigrationHold(reserve.api))        # роль без пары — migration_serves.NoHold()
    mig_restarts.put(reserve_serves.MigrationRestarts(reserve.api))  # роль без пары — migration_serves.NoRestarts()
    # исполнения портов нижних (места — у нижних, в порядке слоёв):
    #   devices.Relocation — migration_serves.Relocation(migration.api)
    #   peers.Window       — migration_serves.Window(migration.api)
    #   configs.Generation — migration_serves.Generation(migration.api)

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`:
  `awg_gen`, `awg_gen_put`, `restart`, `awg_prune`);
- `hold`, `restarts` — места своих портов (берутся при вызове: в начале действия, в такте перезапуска);
- `peers` — `ifaces` (основной первым; окно переезда — роль `moving`), `heads`, `params`, `iface_define`,
  `iface_promote`, `iface_retire`; `devices` — `all`, `wire`, `of_profile`, `twin_add`, `twin_drop`,
  `twin_keep`; `users` — `service`, `person`; `traffic` — `handshakes`; `resolver` — `moving_start`,
  `moving_promote`, `moving_cancel`, `users`; `configs` — `protocol_put` (финал переезда сменой ядра); `slots` —
  `by_device`, `device_put`, `keep_device_moved`; `identity` — `code_retarget`;
- `health` — принимается по форме сборки роли и не зовётся: поколение хоста модуль читает своей стороной
  хоста (`host.awg_gen`), поколение поставки — манифестом;
- `sshaccess` — `port_busy` (кто слушает названный порт на хосте: подготовка второго интерфейса занятый порт не
  берёт); `None` — занятость судится только по портам конфигов AWG;
- `lock` — манифест поставки (`install/awg.lock` рядом с кодом: поколение AmneziaWG и идентификатор протокола
  поставки); `None` — у сборки манифеста нет (поколением поставка не управляет).

Из `base`: ядро (таблица `migration_cohort`, состояние `st_migration`), часы, настройка `model.WATCH_S`, выпуск
событий `events.EMITS`, просьбы планировщику (`migration.restart` — `Timer.after`).

Модуль объявляет ядру: такты `migration.watch`, `migration.restart` (`jobs.py`); шаги старта
`migration.after_restart` (перезапуск после завершения состоялся) и `migration.needed` («ядро ждёт переезда»),
оба до подъёма сокета; «один раз» `migration.ready`. Действий «после доставки» и замечаний нет. Исполнения
портов нижних (`serves.Relocation`, `serves.Window`, `serves.Generation`) строятся над `Built.api` этой сборки.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._host import Host
from awgbot.agent.migration.api import Api, Hold, Restarts
from awgbot.agent.migration.events import ONCE
from awgbot.agent.migration.jobs import jobs
from awgbot.agent.migration.ops import Migration
from awgbot.agent.migration.store import MODULE, Store
from awgbot.agent.peers import api as peers_api
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.common import version

NAME = MODULE


def build(base: Base, *, host: Host, hold: Bind[Hold], restarts: Bind[Restarts], peers: peers_api.Api,
          devices: devices_api.Api, users: users_api.Api, traffic: traffic_api.Api, resolver: resolver_api.Api,
          configs: configs_api.Api, slots: slots_api.Api, identity: identity_api.Api,
          health: health_api.Api | None = None, lock: str | Path | None = version.AWG_LOCK,
          sshaccess: sshaccess_api.Api | None = None) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, strict=base.strict), clock=base.clock, conf=base.conf, events=base.events,
              timer=base.timer, host=host, hold=hold, restarts=restarts, peers=peers, devices=devices, users=users,
              traffic=traffic, resolver=resolver, configs=configs, slots=slots, identity=identity,
              lock=Path(lock) if lock is not None else None, listeners=sshaccess)
    ops = Migration(ctx)
    return Built[Api](NAME, Api, ops, jobs=jobs(base.conf, watch=ops._watch_tick, restart=ops._restart_tick),
                      starts=(Start("migration.after_restart", ops._after_restart),
                              Start("migration.needed", ops._needed)),
                      once=ONCE)


__all__ = ["NAME", "build"]
