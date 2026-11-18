"""Догадки о сборке модуля access — в одном месте: договор называет их не до конца.

Что взято из договора: `access/build.py::build(base, rules=…, fence=…, …) -> Built[Api]` (вид сборки роли в
договоре области «сервис»), порты `Actors`, `Owners`, `Fence` (`access/api.py`), проверки диспетчера —
`access/build.py::guard(built) -> Guard`, исполнения «соседа нет» — `access/serves.py::NoOwners`, `NoFence`.

Догадки (правятся здесь на стыке):
- имена аргументов `build` для мест портов — `actors`, `owners`, `fence`; места — `Bind` (не `Plug`);
- `NoOwners()` и `NoFence()` создаются без аргументов.

Ещё здесь — игрушечный договор `Toy` с правилами всех видов: проверки `Guard` от имён модулей не зависят,
поэтому правило проверяется на операции, у которой ничего, кроме правила, нет.
"""
from __future__ import annotations

import functools
from pathlib import Path
from typing import Any, Mapping

from awgbot.agent.access.model import (ADAPTERS, ADMINS, CHAT, EVERYONE, HANDS, ON_HOST, STAFF, TERMINAL, USERS,
                                       DeviceId, ProfileId, Rule, internal, rule, table)
from awgbot.proto.dispatch import Dispatcher, Op, Session
from awgbot.proto.ops import act, read
from tests5.kit import Stand, bound, fake, stand

TOY = "toy"


class Toy:
    """Игрушечный договор: по операции на вид правила."""

    @read
    @rule(EVERYONE)
    def everyone_read(self) -> int: ...

    @read
    @rule(ADMINS)
    def admin_read(self) -> int: ...

    @read
    @rule(ADMINS, unclaimed=True)
    def unclaimed_read(self) -> int: ...

    @act
    @rule(USERS, via=CHAT)
    def chat_act(self) -> int: ...

    @act
    @rule(ADMINS, via=TERMINAL)
    def term_act(self) -> int: ...

    @act
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def unclaimed_act(self) -> int: ...

    @act
    @rule(ADMINS, via=ON_HOST, fenced=True)
    def fenced_act(self) -> int: ...

    @act
    @rule(ADMINS, via=ON_HOST)
    def unfenced_act(self) -> int: ...

    @act
    @rule(anyone=True, via=CHAT)
    def anyone_act(self) -> int: ...

    @act
    @rule(ADAPTERS, via=CHAT)
    def adapter_act(self) -> int: ...

    @act
    @internal
    def internal_act(self) -> int: ...

    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def own_profile(self, profile: ProfileId | None = None) -> int: ...

    @read
    @rule(HANDS, owning="self", arg="profile")
    def self_profile(self, profile: ProfileId) -> int: ...

    @read
    @rule(HANDS, owning="donor", arg="profile")
    def donor_profile(self, profile: ProfileId) -> int: ...

    @act
    @rule(HANDS, owning="device", arg="device", via=CHAT, target="device")
    def any_device(self, device: DeviceId) -> int: ...

    @act
    @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
    def owned_device(self, device: DeviceId) -> int: ...

    @read
    @rule(STAFF | USERS, owning="profile", arg="profile")
    def staff_profile(self, profile: ProfileId) -> int: ...


class _ToyImpl(Toy):
    """Исполнитель игрушечного договора — диспетчеру, чтобы собрать `Op` (тела не зовутся)."""


def toy_rules(*, drop: tuple[str, ...] = ()) -> dict[str, Rule]:
    """Таблица правил игрушечного договора; `drop` — операции, правило которых «потеряно»."""
    rules = dict(table({TOY: Toy}))
    for name in drop:
        rules.pop(f"{TOY}.{name}")
    return rules


@functools.lru_cache(maxsize=1)
def toy_ops() -> Mapping[str, Op]:
    """Операции игрушечного договора, как их видит диспетчер (`Op`): открыты обоим классам клиентов —
    вход проверяет `Guard`, а не реестр классов диспетчера."""
    disp = Dispatcher(classes=frozenset({"cli", "bot"}), primary=frozenset({"cli", "bot"}))
    disp.add(TOY, Toy, _ToyImpl())
    return disp.ops


# ── сборка модуля ────────────────────────────────────────────────────────────

class Ports:
    """Подставные порты access одного стенда."""

    def __init__(self, *, owners: Any = None, fence: Any = None) -> None:
        from awgbot.agent.access import api as access_api
        self.actors = fake(access_api.Actors)
        self.owners = owners if owners is not None else fake(access_api.Owners)
        self.fence = fence if fence is not None else fake(access_api.Fence)


def access_stand(tmp_path: str | Path, *, rules: Mapping[str, Rule] | None = None, ports: Ports | None = None,
                 role: str = "server") -> tuple[Stand, Ports]:
    """Модуль access своей сборкой над подставными портами."""
    from awgbot.agent.access import build as access_build
    ports = ports or Ports()
    st = stand(access_build.build, "access", tmp_path, role=role,          # type: ignore[arg-type]
               rules=dict(rules if rules is not None else toy_rules()),
               actors=bound(ports.actors, "access.actors"), owners=bound(ports.owners, "access.owners"),
               fence=bound(ports.fence, "access.fence"))
    return st, ports


def no_owners() -> Any:
    from awgbot.agent.access import serves as access_serves
    return access_serves.NoOwners()


def no_fence() -> Any:
    from awgbot.agent.access import serves as access_serves
    return access_serves.NoFence()


def guard(st: Stand) -> Any:
    """Проверки диспетчера собранного модуля."""
    from awgbot.agent.access import build as access_build
    return access_build.guard(st.built)


def check(g: Any, client: str, actor: str | None, op: str, **kwargs: Any) -> None:
    """Обе проверки диспетчера по порядку провода: до разбора аргументов, затем цель."""
    found = toy_ops()[f"{TOY}.{op}"]
    session = Session(client)
    g.authorize(session, actor, found)
    g.authorize_args(session, actor, found, kwargs)


__all__ = ["Ports", "TOY", "Toy", "access_stand", "check", "guard", "no_fence", "no_owners", "toy_ops", "toy_rules"]
