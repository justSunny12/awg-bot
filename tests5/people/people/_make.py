"""Догадки о сборке модуля people — в одном месте.

Стенд — `tests5/people/traffic/_make.py::Area(upto="people")`: под модулем настоящие `access`, `identity`,
`users`, `devices`, `blocks`, `traffic`, `subscription`; достройщик кода приглашения на стенде — само
исполнение `people/serves.py::Invites` (а не заглушка стенда нижних).

Что взято из договора: `people/api.py` (портов нет; исполнение порта нижнего `identity.Completes`
назначения `profile` — `people/serves.py::Invites`); нужды от нижних (`people.md` §8.5).

Догадки (правятся здесь на стыке):
- `people/build.py::build(base, *, access, identity, users, devices, blocks, traffic, subscription)`;
- `people/serves.py::Invites(people_api)` — конструктор берёт исполнителя `Api` модуля.
"""
from __future__ import annotations

from typing import Any


def build_people(stack: Any) -> Any:
    """Догадка: подпись сборки `people`."""
    from awgbot.agent.people import build as people_build
    return people_build.build(stack.base("people"), access=stack.access, identity=stack.identity,
                              users=stack.users, devices=stack.devices, blocks=stack.blocks, traffic=stack.traffic,
                              subscription=stack.subscription)


def invites(api: Any) -> Any:
    """Догадка: исполнение `identity.Completes` назначения `profile` — `people/serves.py::Invites(people_api)`."""
    from awgbot.agent.people import serves as people_serves
    return people_serves.Invites(api)


__all__ = ["build_people", "invites"]
