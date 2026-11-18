"""_say.py — кому и о чём говорит модуль devices: новое устройство, которое администратор завёл
профилю, — владельцу; снятое устройство — второй его стороне (держателю — кто снял: администратор или
владелец; владельцу — что снял держатель); переведённое — получателю, прежнему владельцу и прежнему
держателю; принятая передача — владельцу.

Адресат — участник профиля, если у него есть привязка чата (`users.person`): у кого её нет, тому и
прежде не писали. Получателю и прежнему владельцу, если это профиль администратора, — событием роли
`admin` (интерфейс говорит на все его аккаунты). Имя устройства и имена сторон — какими они были до
действия. Сторону зовут подписью её привязки чата, а нет её — именем профиля. Тот, кто действует, о
своём действии не узнаёт: адресаты — всегда вторая сторона.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Seat
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Person
from awgbot.proto.eventq import Role, To

ADDED: Final = "evt_device_added"
REMOVED: Final = "evt_device_removed"
REASSIGNED: Final = "evt_device_reassigned"
HANDED_OVER: Final = "evt_device_handed_over"

By = Literal["admin", "owner", "holder"]                 # кто снял устройство
Ref = dict[str, object]


def ref(id_: int, name: str) -> Ref:
    return {"id": int(id_), "name": str(name)}


@dataclass(frozen=True)
class Scene:
    """Снимаемое устройство до снятия: оно само, его стороны и кто снимает."""
    device: Ref
    by: By
    owner: Person
    holder: Person | None


@dataclass(frozen=True)
class Say:
    events: Emitter
    users: users_api.Api

    def person(self, profile: ProfileId) -> Person:
        return self.users.person(profile)

    @staticmethod
    def side(person: Person) -> Ref:
        """Сторона — подписью привязки чата, а нет её — именем профиля."""
        return ref(person.profile, person.label or person.name)

    @staticmethod
    def _to(person: Person | None, role: Role) -> To | None:
        if person is None or not person.reachable or person.participant is None:
            return None
        return To(role=role, participant=int(person.participant))

    def added(self, owner: Person, device: Ref, used: int, limit: int) -> None:
        """Владельцу — «администратор добавил в твой профиль устройство» с местами после добавления.
        Профиль администратора своё устройство видит на экране."""
        to = self._to(owner, "user")
        if to is None or owner.admin or owner.service:
            return
        self.events.emit(ADDED, "by_admin", {"profile": ref(owner.profile, owner.name), "device": device,
                                             "used": int(used), "limit": int(limit)}, to=[to])

    def removed(self, scene: Scene, seats: Seat | None, *, with_profile: bool = False) -> None:
        """Снял держатель — владельцу «удалил у себя» с его местами после снятия; снял администратор
        или владелец, удалён профиль — держателю, если он был."""
        if scene.by == "holder" and not with_profile:
            to = self._to(scene.owner, "user")
            if to is not None and seats is not None and scene.holder is not None:
                self.events.emit(REMOVED, "by_holder", {"device": scene.device, "holder": self.side(scene.holder),
                                                        "used": int(seats.used), "limit": int(seats.limit)}, to=[to])
            return
        gone = self._to(scene.holder, "holder")
        if gone is None:
            return
        if with_profile:
            self.events.emit(REMOVED, "profile_deleted", {"device": scene.device}, to=[gone])
        elif scene.by == "owner":
            self.events.emit(REMOVED, "by_owner", {"device": scene.device, "owner": self.side(scene.owner)},
                             to=[gone])
        else:
            self.events.emit(REMOVED, "by_admin", {"device": scene.device}, to=[gone])

    def moved(self, device: Ref, recipient: Person, seat: Seat, slot_added: bool, donor: Person | None,
              donor_seat: Seat | None, holder: Person | None) -> None:
        """Получателю — «добавлено» (с местом — «и место под него»), прежнему владельцу —
        «перенесено», прежнему держателю — «устройство передано другому»."""
        to_ref = ref(recipient.profile, recipient.name)
        to = self._to(recipient, "user")
        if to is not None:
            fields: dict[str, object] = {"device": device, "to": to_ref, "used": int(seat.used),
                                         "limit": int(seat.limit)}
            variant = "to_with_slot" if slot_added else "to"
            # получатель-администратор читает «добавлено» на всех своих аккаунтах: роль admin
            self.events.emit(REASSIGNED, variant, fields, to=None if recipient.admin else [to])
        if donor is not None and donor_seat is not None:
            back = self._to(donor, "user")
            if back is not None:
                fields = {"device": device, "to": to_ref, "from": ref(donor.profile, donor.name),
                          "used": int(donor_seat.used), "limit": int(donor_seat.limit)}
                self.events.emit(REASSIGNED, "from", fields, to=None if donor.admin else [back])
        gone = self._to(holder, "holder")
        if gone is not None:
            self.events.emit(REASSIGNED, "holder", {"device": device, "to": to_ref}, to=[gone])

    def handed_over(self, device: Ref, owner: Person, holder: Ref) -> None:
        """Владельцу — «устройство передано»: кто его теперь держит."""
        to = self._to(owner, "user")
        if to is not None:
            self.events.emit(HANDED_OVER, "", {"device": device, "holder": holder}, to=[to])


__all__ = ["ADDED", "By", "HANDED_OVER", "REASSIGNED", "REMOVED", "Ref", "Say", "Scene", "ref"]
