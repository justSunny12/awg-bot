"""_say.py — кому и о чём говорит модуль blocks: ручная блокировка и её снятие — второй стороне
устройства (владельцу, держателю) и владельцу и держателям закрытого профиля. Событиями в транзакции
действия: откат — ни слова.

Имена в полях — какими они были до действия. Адресат — участник профиля в роли владельца (`user`) или
держателя (`holder`), если у него есть привязка чата: у кого её нет, тому и прежде не писали. Тому, кто
действует, о его же действии не говорят: итог он видит сам. Держателя в поле зовут подписью его
привязки чата, а нет её — именем профиля.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Person
from awgbot.proto.eventq import Role, To

BLOCKED: Final = "evt_profile_blocked"
UNBLOCKED: Final = "evt_profile_unblocked"

By = Literal["admin", "owner", "holder"]                 # кто закрыл или открыл
Ref = dict[str, object]


def ref(id_: int, name: str) -> Ref:
    return {"id": int(id_), "name": str(name)}


@dataclass(frozen=True)
class Scene:
    """Устройство до действия: оно само и его стороны."""
    device: Ref
    owner: Person
    holder: Person | None


@dataclass(frozen=True)
class Lent:
    """Переданное устройство закрываемого профиля и его держатель."""
    device: Ref
    holder: Person


@dataclass(frozen=True)
class Say:
    events: Emitter
    users: users_api.Api

    def person(self, profile: ProfileId) -> Person:
        return self.users.person(profile)

    @staticmethod
    def _to(person: Person | None, role: Role, skip: frozenset[int]) -> To | None:
        if person is None or person.profile in skip or not person.reachable or person.participant is None:
            return None
        return To(role=role, participant=int(person.participant))

    @staticmethod
    def side(person: Person) -> Ref:
        return ref(person.profile, person.label or person.name)

    def _sides(self, scene: Scene, skip: frozenset[int]) -> list[tuple[To, bool]]:
        """(адресат, сторона — владелец) обеих сторон устройства, кроме действующего."""
        out: list[tuple[To, bool]] = []
        owner = self._to(scene.owner, "user", skip)
        if owner is not None:
            out.append((owner, True))
        holder = self._to(scene.holder, "holder", skip)
        if holder is not None:
            out.append((holder, False))
        return out

    def device(self, scene: Scene, by: By, *, blocked: bool, by_admin: bool, skip: frozenset[int]) -> None:
        """Слова об устройстве. `by_admin` — «администратором» говорится, только когда нажал человек
        (у действия есть актор)."""
        for to, owner_side in self._sides(scene, skip):
            fields: dict[str, object] = {"profile": ref(scene.owner.profile, scene.owner.name),
                                         "device": scene.device}
            if by == "holder" and owner_side and scene.holder is not None:
                fields["holder"] = self.side(scene.holder)       # владельцу — кто из держателей
            if blocked and by == "admin":
                self.events.emit(BLOCKED, "device_by_admin", {**fields, "by_admin": by_admin}, to=[to])
            elif blocked:
                self.events.emit(BLOCKED, "device_by_owner" if by == "owner" else "device_by_holder", fields,
                                 to=[to])
            else:
                self.events.emit(UNBLOCKED, "device_by_holder" if by == "holder" else "device", fields, to=[to])

    def profile_blocked(self, owner: Person, lent: list[Lent], *, skip: frozenset[int]) -> None:
        """Профиль закрыт администратором с уведомлением: владельцу — о профиле, держателям — о
        переданных им устройствах (`by_admin` — всегда: профиль закрывает только администратор)."""
        profile = ref(owner.profile, owner.name)
        to = self._to(owner, "user", skip)
        if to is not None:
            self.events.emit(BLOCKED, "profile_by_admin", {"profile": profile}, to=[to])
        for one in lent:
            gone = self._to(one.holder, "holder", skip)
            if gone is not None:
                self.events.emit(BLOCKED, "device_by_admin",
                                 {"profile": profile, "device": one.device, "by_admin": True}, to=[gone])

    def profile_unblocked(self, owner: Person, told_owner: bool, lent: list[Lent], *, skip: frozenset[int]) -> None:
        """Снята видимая ручная причина: владельцу — если у профиля причин не осталось вовсе
        (`told_owner`), держателям — у чьих устройств их не осталось (`lent`)."""
        profile = ref(owner.profile, owner.name)
        to = self._to(owner, "user", skip) if told_owner else None
        if to is not None:
            self.events.emit(UNBLOCKED, "profile", {"profile": profile}, to=[to])
        for one in lent:
            gone = self._to(one.holder, "holder", skip)
            if gone is not None:
                self.events.emit(UNBLOCKED, "device", {"profile": profile, "device": one.device}, to=[gone])


__all__ = ["BLOCKED", "By", "Lent", "Ref", "Say", "Scene", "UNBLOCKED", "ref"]
