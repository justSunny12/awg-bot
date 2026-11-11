"""Стенд модуля прав агента: настоящая идентичность на пустой базе ядра,
подставное владение профилями и устройствами, люди всех видов.

Кто есть на стенде:
- администратор — `telegram:1` и терминал `cli:root` (терминал достаётся ему при назначении);
- пользователь — `telegram:500`, свой профиль 50 «Вера»;
- держатель — `telegram:600`, профиль-держатель 70, ему передано устройство 40 профиля 51;
- администратор второго сервера — `telegram:900`;
- ключи API пользователя и администратора;
- посторонний `telegram:777` — без участника.

Устройства: 41 — своё у пользователя (профиль 50), 42 — чужое (профиль 52).
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator

from awgbot.agent.access.ops import Access
from awgbot.agent.access.policy import POLICY
from awgbot.proto.dispatch import Session
from tests.identstand import Stand, tg

USER_PROFILE = 50
HOLDER_PROFILE = 70
HELD_DEVICE = 40
OWN_DEVICE = 41
FOREIGN_DEVICE = 42
FOREIGN_PROFILE = 52


class Owners:
    """Подставное владение: что сказали бы модули профилей и устройств.
    Каждое обращение записывается — с отметкой, шло ли оно под снимком."""

    def __init__(self, inside: Callable[[], bool] = lambda: False) -> None:
        self.profiles: dict[int, tuple[int | None, int | None, str]] = {}
        self.holds: dict[int, list[int]] = {}
        self.devices: dict[int, tuple[int | None, int | None]] = {}
        self.calls: list[tuple[str, int, bool]] = []
        self._inside = inside

    def profile_of(self, participant: int) -> tuple[int | None, int | None, str]:
        self.calls.append(("profile_of", participant, self._inside()))
        return self.profiles.get(participant, (None, None, ""))

    def held(self, holder: int) -> list[int]:
        self.calls.append(("held", holder, self._inside()))
        return list(self.holds.get(holder, []))

    def device_owners(self, device: int) -> tuple[int | None, int | None]:
        self.calls.append(("device_owners", device, self._inside()))
        return self.devices.get(device, (None, None))


class Counted:
    """Идентичность, которая считает обращения к `of_binding` (и отмечает,
    шли ли они под снимком); остальное — как у настоящей."""

    def __init__(self, ident: Any, inside: Callable[[], bool]) -> None:
        self._ident = ident
        self._inside = inside
        self.lookups: list[tuple[str, str, bool]] = []

    def of_binding(self, provider: str, subject: str) -> Any:
        self.lookups.append((provider, subject, self._inside()))
        return self._ident.of_binding(provider, subject)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ident, name)


@dataclass
class People:
    admin: int
    user: int
    holder: int
    peer: int
    user_key: str
    admin_key: str
    user_key_text: str
    admin_key_text: str
    actors: dict[str, str | None] = field(default_factory=dict)
    # что о ролях каждого вида актора знает стенд — не спрашивая модуль прав
    roles: dict[str, frozenset[str] | None] = field(default_factory=dict)


class AccessStand:
    def __init__(self, path: Path, *, policy: Any = POLICY) -> None:
        self.ids = Stand(path)
        self.kernel = self.ids.kernel
        self.depth = 0
        self.owners = Owners(lambda: self.depth > 0)
        self.ident = Counted(self.ids.ident, lambda: self.depth > 0)
        self.actor: str | None = None
        self.access = Access(identity=self.ident, owners=self.owners, actor=lambda: self.actor, policy=policy,
                             snapshot=self._snapshot)
        self.people = self._populate()

    @contextlib.contextmanager
    def _snapshot(self) -> Iterator[None]:
        """Снимок ядра с отметкой «внутри» — по ней видно, какие чтения шли под ним."""
        with self.kernel.snapshot():
            self.depth += 1
            try:
                yield
            finally:
                self.depth -= 1

    def _populate(self) -> People:
        i = self.ids.ident
        self.ids.actor = "cli:root"
        admin = i.admin_put([tg(1, "Анна", "anna")]).id
        user = self.ids.user(500, target=USER_PROFILE)
        code = i.code_issue("holder", HELD_DEVICE).code
        self.ids.actor = "telegram:600"
        holder = i.claim(code).participant
        self.ids.actor = "cli:root"
        peer = i.peer_admin_put([tg(900, "Олег")]).id
        uk = i.apikey_issue(user)
        ak = i.apikey_issue(admin)
        self.owners.profiles[user] = (USER_PROFILE, None, "Вера")
        self.owners.profiles[holder] = (None, HOLDER_PROFILE, "")
        self.owners.holds[HOLDER_PROFILE] = [HELD_DEVICE]
        self.owners.devices[HELD_DEVICE] = (51, HOLDER_PROFILE)
        self.owners.devices[OWN_DEVICE] = (USER_PROFILE, None)
        self.owners.devices[FOREIGN_DEVICE] = (FOREIGN_PROFILE, None)
        people = People(admin, user, holder, peer, uk.id, ak.id, uk.key, ak.key)
        people.actors = {
            "stranger": "telegram:777", "user": "telegram:500", "holder": "telegram:600",
            "admin_tg": "telegram:1", "admin_cli": "cli:root", "peer_admin": "telegram:900",
            "key_user": f"apikey:{uk.id}", "key_admin": f"apikey:{ak.id}", "guest": "guest:x", "nobody": None,
        }
        people.roles = {
            "stranger": frozenset(), "user": frozenset({"user"}), "holder": frozenset({"holder"}),
            "admin_tg": frozenset({"admin"}), "admin_cli": frozenset({"admin"}),
            "peer_admin": frozenset({"peer_admin"}), "key_user": frozenset({"user"}),
            "key_admin": frozenset({"admin"}), "guest": frozenset(), "nobody": None,
        }
        self.ident.lookups.clear()
        self.owners.calls.clear()
        return people

    def rows(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return self.ids.rows(sql, args)

    def close(self) -> None:
        self.ids.close()


def op(name: str) -> Any:
    """Операция глазами проверки прав: ей нужно только имя."""
    return SimpleNamespace(name=name)


SESSION = Session("bot")


def provider_of(actor: str | None) -> str:
    return "" if actor is None else actor.partition(":")[0]
