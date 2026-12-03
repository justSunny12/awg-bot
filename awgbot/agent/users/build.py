"""build.py — сборка модуля users.

    dependents: Bind[tuple[users_needs.Dependents, ...]] = Bind("users.dependents")
    users = users_build.build(base, identity=identity.api, access=access.api, dependents=dependents)
    …                                                          # верхние модули
    dependents.put((devices_serves.Dependents(devices.api), blocks_serves.Dependents(blocks.api),
                    traffic_serves.Dependents(traffic.api), subscription_serves.Dependents(subscription.api),
                    routing_serves.Dependents(routing.api)))  # в порядке слоёв

Что сборка обязана дать (договор сборки сверх `api.py`):
- `identity` — договор идентичности: кто администратор (`admin`), участник и его привязки (`get`),
  коды приглашения (`code_issue`, `code_drop`), уход участника снятого профиля (`participant_drop`);
- `access` — договор модуля прав: модуль зовёт только `access.changed()` без актора в своей
  транзакции записи (профиль получил участника, профиль заведён или снят);
- `dependents` — место перечня исполнений `Dependents`; берётся при каждом снятии профиля, а не при
  сборке: `put` — после того, как собраны верхние, до первого вызова. Пустой перечень законен
  (роль, где по профилю ни у кого нет строк);
- из `base` модуль берёт ядро (таблицы `store/schema.py`; ключей состояния нет), часы (моменты
  заведения и снимков) и выпуск события `evt_profile_terms_changed`;
- база роли несёт таблицы идентичности (`participants` — внешний ключ `clients.participant_id`), а
  снятие профиля опирается на внешние ключи соседей без каскада (`devices.client_id`): устройство,
  оставшееся у профиля, — `failed{not_empty}`.

Шаги старта — `starts.py`, в этом порядке, оба до подъёма сокета: `users.service_profile`
(обязательный: служебный профиль есть всегда — `users.service()` до него отказывает) и
`users.admin_profile` (страховка профиля администратора). Исполнение порта `identity.AdminProfile` —
`serves.AdminProfile(users.api)`. Тактов и стороны хоста нет.
"""
from __future__ import annotations

from awgbot.agent.access import api as access_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.users import _merge
from awgbot.agent.users import starts
from awgbot.agent.users._say import Say
from awgbot.agent.users.api import Api
from awgbot.agent.users.needs import Dependents
from awgbot.agent.users.ops import Users
from awgbot.agent.users.store import MODULE, Store


def build(base: Base, *, identity: identity_api.Api, access: access_api.Api,
          dependents: Bind[tuple[Dependents, ...]]) -> Built[Api]:
    store = Store(base.kernel)
    api = Users(store, clock=base.clock, identity=identity, say=Say(events=base.events, access=access),
                dependents=dependents)
    steps = (Start("users.service_profile", lambda: starts.service_profile(store, base.clock), fatal=True),
             Start("users.admin_profile", lambda: starts.admin_profile(api)))
    return Built(name=MODULE, contract=Api, api=api, starts=steps, merge={"main": lambda m: _merge.step(store, m)})


__all__ = ["build"]
