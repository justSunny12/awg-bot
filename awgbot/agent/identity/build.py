"""build.py — сборка модуля identity.

    invites: Bind[identity_api.Completes] = Bind("identity.completes.profile")
    handovers: Bind[identity_api.Completes] = Bind("identity.completes.holder")
    profiled: Bind[identity_api.Profiled] = Bind("identity.profiled")
    peer_named: Bind[identity_api.PeerNamed] = Bind("identity.peer_named")
    identity = identity_build.build(base, access=access.api,
                                    completes={"profile": invites, "holder": handovers},
                                    profiled=profiled, peer_named=peer_named)
    …                                                          # верхние модули
    invites.put(people_serves.Invites(people.api)); handovers.put(devices_serves.Handovers(devices.api))
    profiled.put(users_serves.Profiled(users.api))             # шлюз: identity_serves.NoProfiles()
    peer_named.put(reserve_serves.PeerNamed(reserve.api))      # роль без пары: identity_serves.NoPeer()
    actors.put(identity_serves.Actors(identity.api))           # порт `access.Actors`

Что сборка обязана дать (договор сборки сверх `api.py`):
- `access` — договор модуля прав: модуль зовёт только `access.changed(actor)` в своей транзакции
  записи (принятый код — с актором предъявившего; назначение администратора, слово пары,
  заведённый участник установки, убранный участник — без актора);
- `completes` — места достройщиков по назначению кода (`profile`, `holder`). Назначения нет в
  перечне — код этого назначения не открывается (`failed{target_gone}`); у шлюза оба места —
  `identity_serves.NoCompletes()` (тот же отказ);
- `profiled`, `peer_named` — места портов «есть ли у участника профиль» и «кого пара называет
  администратором второго сервера»; у шлюза — `NoProfiles()`, `NoPeer()`;
- все места берутся при вызове операции, а не при сборке: `put` — после того, как собраны
  верхние, до первого вызова;
- из `base` модуль берёт ядро (таблицы `store/schema.py`, состояние `st_identity` — счёт неверных
  кодов администратора), часы (сроки кодов, отметки «написал»), выпуск события
  `evt_service_admin_access_changed` и актора вызова (кто предъявляет код, кто отмечает свою
  привязку, кем выпущен код). Тактов, шагов старта и стороны хоста у модуля нет.
"""
from __future__ import annotations

from typing import Mapping

from awgbot.agent.access import api as access_api
from awgbot.agent.identity._say import Say
from awgbot.agent.identity.api import Api, Completes, PeerNamed, Profiled
from awgbot.agent.identity.model import TargetPurpose
from awgbot.agent.identity.ops import Identity
from awgbot.agent.identity.store import MODULE, Store
from awgbot.agent.kernel.wiring import Base, Bind, Built


def build(base: Base, *, access: access_api.Api, completes: Mapping[TargetPurpose, Bind[Completes]],
          profiled: Bind[Profiled], peer_named: Bind[PeerNamed]) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    say = Say(events=base.events, access=access)
    api = Identity(store, clock=base.clock, actor=base.actor, say=say, completes=completes, profiled=profiled,
                   peer_named=peer_named)
    return Built(name=MODULE, contract=Api, api=api)


__all__ = ["build"]
