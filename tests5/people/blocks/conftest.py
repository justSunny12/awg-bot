"""Стенд blocks: настоящие access, identity, users, devices под ним (исполнения портов `devices.Lifecycle` и
`users.Dependents` у blocks — свои, в перечнях), список блокировок ядра — подставной за `fw.drop_*`.

`w.closed()` — что закрыто в ядре сейчас; `w.reasons(d)` — причины устройства чтением договора.
"""
from __future__ import annotations

from typing import Any

import pytest

from ..devices._make import Window, Wires
from ..users._make import People, dependents_journal
from ._make import Drops, Health


class World(People):
    def __init__(self, tmp_path: Any, *, following: Any = None) -> None:
        self.wires, self.window, self.drops, self.health = Wires(), Window(), Drops(), Health()
        _, deps = dependents_journal(("traffic", "subscription", "routing"))
        from ..devices._make import lifecycle_journal
        _, life = lifecycle_journal(("traffic", "routing", "slots"))
        ports: dict[str, Any] = {"wires": self.wires, "window": self.window, "drops": self.drops,
                                 "health": self.health}
        if following is not None:
            ports["following"] = following
        super().__init__(tmp_path, upto="blocks", dependents=deps, lifecycle=life, **ports)

    def dev(self, profile: Any, name: str = "Phone", *, as_: Any = None) -> Any:
        if as_ is None:
            part = self.users.get(profile).participant
            as_ = int(self.identity.get(part).chat.subject) if part is not None else None
        with self.as_(as_):
            return self.devices.add(profile, name).id

    def hand(self, device: Any, owner_tg: int, to_tg: int) -> Any:
        with self.as_(owner_tg):
            code = self.devices.handover(device).code
        with self.as_(to_tg):
            self.identity.claim(code, "", "")
        return self.devices.get(device).holder

    def addr(self, device: Any) -> str:
        return str(self.devices.get(device).address)

    def reasons(self, device: Any) -> list[str]:
        return list(self.blocks.device(device).reasons)

    def closed(self) -> set[str]:
        return self.drops.closed()


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)


@pytest.fixture
def make(tmp_path):
    def _make(**kw: Any) -> World:
        return World(tmp_path, **kw)
    return _make
