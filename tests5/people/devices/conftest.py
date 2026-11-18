"""Стенд devices: настоящие access, identity, users под ним; пиры — подставной конфиг за портом `Peering`;
исполнения `Lifecycle` модулей выше — подставные, в порядке слоёв, с общим журналом.

`w.dev(profile, as_=700)` — устройство, заведённое владельцем из чата; `w.hand(device, owner_tg, to_tg)` —
устройство, переданное кодом другому аккаунту.
"""
from __future__ import annotations

from typing import Any

import pytest

from ..users._make import People, dependents_journal
from ._make import Window, Wires, lifecycle_journal


class World(People):
    def __init__(self, tmp_path: Any, *, settings: dict[str, object] | None = None, reserved: Any = None) -> None:
        self.life, fakes = lifecycle_journal()
        self.leaving, deps = dependents_journal(("blocks", "traffic", "subscription", "routing"))
        self.wires = Wires()
        self.window = Window()
        ports: dict[str, Any] = {"wires": self.wires, "window": self.window}
        if reserved is not None:
            ports["reserved"] = reserved
        super().__init__(tmp_path, upto="devices", settings=settings, dependents=deps, lifecycle=fakes, **ports)

    def dev(self, profile: Any, name: str = "Phone", *, as_: Any = None) -> Any:
        """Устройство профиля; `as_` — аккаунт Telegram, от чьего имени заведено (по умолчанию — владельца)."""
        if as_ is None:
            part = self.users.get(profile).participant
            as_ = self.identity.get(part).chat.subject if part is not None else None
            as_ = int(as_) if as_ is not None else None
        with self.as_(as_):
            return self.devices.add(profile, name).id

    def hand(self, device: Any, owner_tg: int, to_tg: int, label: str = "") -> Any:
        """Передать устройство кодом: владелец выпускает код, другой аккаунт его предъявляет."""
        with self.as_(owner_tg):
            code = self.devices.handover(device).code
        with self.as_(to_tg):
            return self.identity.claim(code, label, "")


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)


@pytest.fixture
def make(tmp_path):
    """Стенд с настройками пула или адресами, которым доверяют шлюзы."""
    def _make(**kw: Any) -> World:
        return World(tmp_path, **kw)
    return _make


__all__ = ["World"]
