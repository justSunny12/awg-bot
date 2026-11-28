"""needs.py — порты модуля access: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from awgbot.agent.access.model import DeviceId, HeldRef, Name, ParticipantId, ProfileId, StoredRole, Via


@dataclass(frozen=True)
class Seen:
    """Участник актора глазами модуля идентичности."""
    participant: ParticipantId
    roles: list[StoredRole]
    name: Name                           # подпись участника (если у профиля имени нет)


class Actors(Protocol):
    """Участники — порт к модулю идентичности. Исполнение — `identity/serves.py::Actors` (над
    своими чтениями привязок и ролей)."""

    def of_actor(self, provider: Via, subject: str) -> Seen | None:
        """Участник по привязке актора; нет привязки — `None`."""

    def unclaimed(self) -> bool:
        """Роли `admin` нет ни у кого (установка без администратора)."""


class Owners(Protocol):
    """Владение — порт к модулям профилей и устройств. Исполнение — `devices/serves.py::Owners`
    (над `users.of_participant` и своими записями); у шлюза — `access/serves.py::NoOwners`."""

    def profile_of(self, participant: ParticipantId) -> tuple[ProfileId | None, ProfileId | None, Name]:
        """(свой профиль, профиль вида «держатель», имя профиля); нет профиля — (`None`, `None`, "").
        Профиль у участника один: обычный — первым, заведённый под переданное устройство — вторым."""

    def held(self, holder: ProfileId) -> list[HeldRef]:
        """Устройства, переданные профилю, и профили их владельцев."""

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        """(владелец, держатель) устройства; устройства нет — (`None`, `None`)."""


__all__ = ["Actors", "Owners", "Seen"]
