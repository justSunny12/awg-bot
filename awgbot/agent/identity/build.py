"""build.py — сборка модуля identity.

    invites: Bind[identity_needs.Completes] = Bind("identity.completes.profile")
    handovers: Bind[identity_needs.Completes] = Bind("identity.completes.holder")
    admin_profile: Bind[identity_needs.AdminProfile] = Bind("identity.admin_profile")
    identity = identity_build.build(base, access=access.api,
                                    completes={"profile": invites, "holder": handovers}, admin_profile=admin_profile)
    …                                                          # верхние модули
    invites.put(people_serves.Invites(people.api)); handovers.put(devices_serves.Handovers(devices.api))
    admin_profile.put(users_serves.AdminProfile(users.api))
    actors.put(identity_serves.Actors(identity.api))           # порт `access.Actors`

Что сборка обязана дать (договор сборки сверх `api.py`):
- `access` — договор модуля прав: модуль зовёт только `access.changed(actor)` в своей транзакции
  записи (принятый код — с актором предъявившего; назначение администратора,
  заведённый участник установки, убранный участник — без актора);
- `completes` — места достройщиков по назначению кода (`profile`, `holder`). Назначения нет в
  перечне — код этого назначения не открывается (`failed{target_gone}`); у шлюза оба места —
  `identity_serves.NoCompletes()` (тот же отказ);
- `admin_profile` — место порта профиля администратора (`AdminProfile`): зовётся в транзакции, где у
  участника появилась роль; у шлюза — `identity_serves.NoAdminProfile()`;
- `new_code` — выпуск кода по назначению (умолчание — `codes.new_code`, случайное тело); стенду экранов —
  предсказуемый счёт, чтобы коды в лентах совпадали с эталонами. Код не по форме `model.purpose_of` не
  предъявить — выпуск обязан её держать;
- все места берутся при вызове операции, а не при сборке: `put` — после того, как собраны
  верхние, до первого вызова;
- из `base` модуль берёт ядро (таблицы `store/schema.py`, состояние `st_identity` — счёт неверных
  кодов администратора), часы (сроки кодов, отметки «написал»), выпуск события
  `evt_service_admin_access_changed` и актора вызова (кто предъявляет код, кто отмечает свою
  привязку, кем выпущен код). Тактов, шагов старта и стороны хоста у модуля нет.
"""
from __future__ import annotations

from typing import Callable, Mapping

from awgbot.agent.access import api as access_api
from awgbot.agent.identity import _merge, codes
from awgbot.agent.identity._say import Say
from awgbot.agent.identity.api import Api
from awgbot.agent.identity.needs import AdminProfile, Completes
from awgbot.agent.identity.model import Purpose, TargetPurpose
from awgbot.agent.identity.ops import Identity
from awgbot.agent.identity.store import MODULE, Store
from awgbot.agent.kernel.wiring import Base, Bind, Built


def build(base: Base, *, access: access_api.Api, completes: Mapping[TargetPurpose, Bind[Completes]],
          admin_profile: Bind[AdminProfile], new_code: Callable[[Purpose], str] = codes.new_code) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    say = Say(events=base.events, access=access)
    api = Identity(store, clock=base.clock, actor=base.actor, say=say, completes=completes,
                   admin_profile=admin_profile, new_code=new_code)
    return Built(name=MODULE, contract=Api, api=api, merge={"main": lambda m: _merge.step(store, m, base.clock)})


__all__ = ["build"]
