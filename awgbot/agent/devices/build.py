"""build.py — сборка модуля devices.

    peering: Bind[devices_api.Peering] = Bind("devices.peering")
    lifecycle: Bind[tuple[devices_api.Lifecycle, ...]] = Bind("devices.lifecycle")
    relocation: Bind[devices_api.Relocation] = Bind("devices.relocation")
    reserved: Bind[devices_api.Reserved] = Bind("devices.reserved")
    devices = devices_build.build(base, users=users.api, identity=identity.api, access=access.api,
                                  peering=peering, lifecycle=lifecycle, relocation=relocation,
                                  reserved=reserved)
    …                                                          # верхние модули
    peering.put(peers_serves.Peering(peers.api))
    lifecycle.put((blocks_serves.Lifecycle(blocks.api), traffic_serves.Lifecycle(traffic.api),
                   routing_serves.Lifecycle(routing.api), slots_serves.Lifecycle(slots.api)))   # порядок слоёв
    relocation.put(migration_serves.Relocation(migration.api))  # роль без переезда: devices_serves.NoRelocation()
    reserved.put(slots_serves.Reserved(slots.api))             # роль без слотов: devices_serves.NoReserved()
    owners.put(devices_serves.Owners(devices.api))             # порт `access.Owners`
    handovers.put(devices_serves.Handovers(devices.api))       # порт `identity.Completes` назначения `holder`
    # в перечне `users.Dependents` — первым: devices_serves.Dependents(devices.api)

Что сборка обязана дать (договор сборки сверх `api.py`):
- `users` — договор профилей: профиль и его места (`get`, `admin`, `service`, `list(order="name")`),
  кому сказать (`person`), участник профиля (`of_participant`), держатель (`holder_ensure`), место
  под устройство (`limit_raise`);
- `identity` — коды передачи (`code_issue`, `code_drop`, `code_live`, `code_retarget`), кто
  администратор (`admin`), участник и его привязки (`get`);
- `access` — кто действует (`whoami`: по нему — кто снял устройство, добавляет ли место
  администратор) и «ответ `whoami` устарел» (`changed`) в транзакции записи. Вызов без актора (свой
  процесс) — как администратор, `whoami` тогда не зовётся;
- четыре места портов — берутся при каждом обращении, а не при сборке: `put` — после того, как
  собраны верхние, до первого вызова. `Peering` зовётся и в чтениях (имя основного интерфейса — у
  записей с пустым интерфейсом), `Relocation.state()` — в каждом чтении (какая запись пары видна),
  `Reserved` — при выдаче адреса. Перечень `Lifecycle` пуст — законно (строк по устройству ни у
  кого нет);
- из `base` модуль берёт ядро (таблицы `store/schema.py`, ключ состояния `st_devices` — отметку
  первого устройства администратора), часы (моменты заведения и снимков), настройки пула адресов
  (`IP_HOST_START`, `IP_HOST_END`; адреса — не раньше `.2`), выпуск событий своих записей каталога и
  актора вызова;
- база роли несёт таблицу профилей (`clients` — внешние ключи владельца и держателя) и строки
  соседей по устройству с каскадом или через `Lifecycle`.

Исполнения `serves.py` (`Owners`, `Handovers`, `Dependents`) строятся только над `Api`, который
отдала эта `build` (`AssemblyError` иначе). Тактов, шагов старта и своей стороны хоста у модуля нет:
пир — портом `Peering`, пара ключей — ядром агента (`kernel/wgkeys.py`).
"""
from __future__ import annotations

from awgbot.agent.access import api as access_api
from awgbot.agent.devices._core import Core
from awgbot.agent.devices._say import Say
from awgbot.agent.devices.api import Api, Lifecycle, Peering, Relocation, Reserved
from awgbot.agent.devices.ops import Devices
from awgbot.agent.devices.store import MODULE, Store
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Bind, Built
from awgbot.agent.users import api as users_api


def build(base: Base, *, users: users_api.Api, identity: identity_api.Api, access: access_api.Api,
          peering: Bind[Peering], lifecycle: Bind[tuple[Lifecycle, ...]], relocation: Bind[Relocation],
          reserved: Bind[Reserved]) -> Built[Api]:
    core = Core(store=Store(base.kernel, strict=base.strict), clock=base.clock, conf=base.conf, users=users,
                identity=identity, access=access, say=Say(events=base.events, users=users), actor=base.actor,
                peering=peering, lifecycle=lifecycle, relocation=relocation, reserved=reserved)
    return Built(name=MODULE, contract=Api, api=Devices(core))


__all__ = ["build"]
