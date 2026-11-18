"""build.py — сборка модуля access.

    rules = access_model.table(apis)                           # первая строка функции роли
    actors: Bind[access_api.Actors] = Bind("access.actors")
    owners: Bind[access_api.Owners] = Bind("access.owners")
    fence: Bind[access_api.Fence] = Bind("access.fence")
    access = access_build.build(base, rules=rules, actors=actors, owners=owners, fence=fence)
    …                                                          # верхние модули
    actors.put(identity_serves.Actors(identity.api))
    owners.put(devices_serves.Owners(devices.api))             # шлюз: access_serves.NoOwners()
    fence.put(reserve_serves.Fence(reserve.api))               # роль без пары: access_serves.NoFence()
    checks = access_build.guard(access)                        # проверки прав диспетчеру

Что сборка обязана дать (договор сборки сверх `api.py`):
- `rules` — таблица правил роли (`model.table`): по ней и только по ней решаются права; операции
  вне таблицы — `denied{no_rule}`;
- три места портов `Bind`: `actors`, `owners`, `fence`. Исполнения берутся при каждом обращении,
  а не при сборке: `put` — после того, как собраны верхние, до первого вызова. Взять
  непоставленное — `AssemblyError` ядра (в проверке ограждения тоже: это ошибка сборки, а не
  «не узнал»);
- из `base` модуль берёт актора вызова (`whoami`), снимок ядра (одна проверка — одно мгновение
  базы) и выпуск сигнала (`changed`). Своих таблиц, ключей, тактов, шагов старта и событий у
  модуля нет;
- `guard(built)` — проверки диспетчера (`api.Guard`) над тем же модулем: зовётся с `Built`,
  который отдала эта же `build`; чужой `Built` — `AssemblyError`.
"""
from __future__ import annotations

from typing import Mapping

from awgbot.agent.access._core import Core
from awgbot.agent.access.api import Actors, Api, Fence, Guard as GuardApi, Owners
from awgbot.agent.access.guard import Guard
from awgbot.agent.access.model import Rule
from awgbot.agent.access.ops import Access
from awgbot.agent.kernel.wiring import AssemblyError, Base, Bind, Built

NAME = "access"


def build(base: Base, *, rules: Mapping[str, Rule], actors: Bind[Actors], owners: Bind[Owners],
          fence: Bind[Fence]) -> Built[Api]:
    core = Core(rules=dict(rules), actors=actors, owners=owners, fence=fence, snapshot=base.kernel.snapshot,
                events=base.events, actor=base.actor)
    return Built(name=NAME, contract=Api, api=Access(core))


def guard(built: Built[Api]) -> GuardApi:
    executor = built.api
    if not isinstance(executor, Access):
        raise AssemblyError(f"проверки прав — только над модулем {NAME} этой сборки")
    return Guard(executor._core)                     # общее исполнителя и проверок — внутри пакета


__all__ = ["NAME", "build", "guard"]
