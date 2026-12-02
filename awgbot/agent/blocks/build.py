"""build.py — сборка модуля blocks.

    pauses: Bind[blocks_needs.Pauses] = Bind("blocks.pauses")
    blocks = blocks_build.build(base, host=blocks_host.Core(host), users=users.api, devices=devices.api,
                                health=health.api, access=access.api, pauses=pauses)
    # в перечне `devices.Lifecycle` — первым: blocks_serves.Lifecycle(blocks.api)
    # в перечне `users.Dependents` — за devices: blocks_serves.Dependents(blocks.api)
    # когда собраны подписки: pauses.put(subscription_serves.Pauses(subscription.api))

Что сборка обязана дать (договор сборки сверх `api.py`):
- `host` — сторона хоста модуля (`_host.Host`; исполнение — `_host/core.py::Core` над клиентом службы
  хоста: `fw.drop_get`, `fw.drop_put`, `fw.drop_live`);
- `users` — профиль (`get`: нет — `no_profile`; служебный и профиль администратора причин не
  раздают и вручную не закрываются) и кому сказать (`person`);
- `devices` — записи устройств: `pair` (запись и её пара; зовётся и в транзакции записи устройства —
  из исполнения `Lifecycle`, запись там уже видна), `of_profile`, `held`, `all`;
- `health` — номер загрузки хоста (`boot`) для сверки после перезагрузки;
- `access` — кто действует (`whoami`) в ручных блокировках; вызов без актора — свой процесс, как
  администратор, `whoami` тогда не зовётся;
- `pauses` — место порта `needs.Pauses` (чья приостановка идёт; исполнение — подписки), привязанное до
  первого чтения причин;
- из `base` модуль берёт ядро (таблицы `store/schema.py`, ключ состояния `st_blocks` — отметку
  загрузки при последней сверке), часы (моменты историй), выпуск событий своих записей каталога и
  актора вызова;
- база роли несёт таблицы профилей и устройств (`clients`, `devices` — внешние ключи строк причин).

Такт — `blocks.sync` периодом монитора, сверка с `prune`; первый — на старте (базу могли сменить без агента).
Исполнения `serves.py` (`Lifecycle`, `Dependents`) строятся только над `Api`, который отдала эта
`build` (`AssemblyError` иначе). Шагов старта нет.
"""
from __future__ import annotations

from awgbot.agent.access import api as access_api
from awgbot.agent.blocks import _merge
from awgbot.agent.blocks._core import Core
from awgbot.agent.blocks._gate import Gate
from awgbot.agent.blocks._host import Host
from awgbot.agent.blocks._say import Say
from awgbot.agent.blocks.api import Api
from awgbot.agent.blocks.needs import Pauses
from awgbot.agent.blocks.ops import Blocks
from awgbot.agent.blocks.store import MODULE, Store
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.sched import Job, Period
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.agent.users import api as users_api
from awgbot.proto.types import Moment


def build(base: Base, *, host: Host, users: users_api.Api, devices: devices_api.Api, health: health_api.Api,
          access: access_api.Api, pauses: Bind[Pauses]) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    core = Core(store=store, clock=base.clock, users=users, devices=devices, health=health, access=access, host=host,
                gate=Gate(base.kernel, store, host), say=Say(events=base.events, users=users), actor=base.actor,
                pauses=pauses)
    api = Blocks(core)

    def tick() -> Moment | None:
        api.sync(prune=True)
        return None
    return Built(name=MODULE, contract=Api, api=api, jobs=(Job("blocks.sync", when=Period("monitor"), run=tick,
                                                                         at_start=True),),
                 merge={"main": lambda m: _merge.step(store, m)})


__all__ = ["build"]
