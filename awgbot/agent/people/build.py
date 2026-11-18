"""build.py — сборка модуля people (сервер; гостевой экземпляр — без `admin_bootstrap`).

    people = people_build.build(base, users=users.api, devices=devices.api, blocks=blocks.api,
                                traffic=traffic.api, subscription=subscription.api, identity=identity.api)
    …
    invites.put(people_serves.Invites(people.api))               # порт `identity.Completes` назначения `profile`

Аргументы (договор сборки сверх общего вида):
- `users` — `create`, `get`, `remove`, `activate`, `of_participant`, `person`, `recipients`, `admin_ensure`;
- `devices` — `add`, `remove_with_profile`, `discard`, `handover`, `of_profile`, `held`, `lent`, `rehome`,
  `seats`, `admin_device`;
- `blocks` — `profile`, `profile_block`, `profile_unblock`; `traffic` — `limit_profile_put`,
  `limit_device_put`; `subscription` — `start`, `pause_admin`, `resume_admin`;
- `identity` — `admin`, `admin_ensure`, `get` (привязка предъявившего код — полю `account`).
Исполнение порта (`serves.Invites`) строится над `Built.api` этой сборки — над чужим объектом отказ
сборки (`AssemblyError`).

Из `base`: ядро (только транзакция сценария под именем модуля — своих таблиц нет), настройка
`notifications.client_events.activation`, выпуск событий `events.EMITS`, актор вызова (терминал хоста —
`cli:…` — у первого устройства администратора). Тактов, шагов старта и стороны хоста нет.
"""
from __future__ import annotations

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.people._ctx import MODULE, Ctx
from awgbot.agent.people.api import Api
from awgbot.agent.people.events import ONCE
from awgbot.agent.people.ops import People
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api

NAME = MODULE


def build(base: Base, *, users: users_api.Api, devices: devices_api.Api, blocks: blocks_api.Api,
          traffic: traffic_api.Api, subscription: subscription_api.Api, identity: identity_api.Api) -> Built[Api]:
    ctx = Ctx(kernel=base.kernel, conf=base.conf, events=base.events, actor=base.actor, users=users, devices=devices,
              blocks=blocks, traffic=traffic, subscription=subscription, identity=identity)
    return Built[Api](NAME, Api, People(ctx), once=ONCE)


__all__ = ["NAME", "build"]
