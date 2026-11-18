"""Сборка модуля people на стенде области — в одном месте.

Стенд — `tests5/people/traffic/_make.py::Area(upto="people")`: под модулем настоящие `access`, `identity`,
`users`, `devices`, `blocks`, `traffic`, `subscription`; достройщик кода приглашения на стенде — само
исполнение `people/serves.py::Invites` (а не заглушка стенда нижних).

Что взято из договора: `people/api.py` (портов нет; исполнение порта нижнего `identity.Completes`
назначения `profile` — `people/serves.py::Invites`); нужды от нижних (`people.md` §8.5); подпись сборки —
докстрока `people/build.py`.

Соседи `blocks` и `subscription` модулю people даются через `Breakable`: тест может заставить один шаг
сценария отказать (`w.ports["people.blocks"].broken.add("profile_unblock")`) — проверка отката
посередине на настоящих соседях; остальные вызовы идут к настоящему модулю как есть.
"""
from __future__ import annotations

from typing import Any, Callable

from awgbot.proto.errors import ApiError


class Breakable:
    """Сосед как есть, кроме операций из `broken`: те отказывают `unavailable` до любой записи."""

    def __init__(self, api: Any) -> None:
        self._api = api
        self.broken: set[str] = set()

    def __getattr__(self, name: str) -> Callable[..., Any]:
        fn = getattr(self._api, name)
        if name not in self.broken:
            return fn

        def refused(*args: Any, **kwargs: Any) -> Any:
            raise ApiError("unavailable", {"why": "DUMMY"})
        return refused


def build_people(stack: Any) -> Any:
    """Сборка `people` по докстроке `people/build.py`."""
    from awgbot.agent.people import build as people_build
    blocks = stack.ports.setdefault("people.blocks", Breakable(stack.blocks))
    subscription = stack.ports.setdefault("people.subscription", Breakable(stack.subscription))
    return people_build.build(stack.base("people"), users=stack.users, devices=stack.devices, blocks=blocks,
                              traffic=stack.traffic, subscription=subscription, identity=stack.identity)


def invites(api: Any) -> Any:
    """Исполнение `identity.Completes` назначения `profile` — `people/serves.py::Invites(people_api)`."""
    from awgbot.agent.people import serves as people_serves
    return people_serves.Invites(api)


__all__ = ["Breakable", "build_people", "invites"]
