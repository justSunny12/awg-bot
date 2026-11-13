"""_say.py — кому и о чём говорит модуль устройств: новое устройство, которое администратор
завёл профилю, — его владельцу; снятое устройство — второй его стороне
(держателю — кто снял: администратор или владелец; владельцу — что снял держатель),
переведённое — получателю, прежнему владельцу и прежнему держателю. Событиями в очередь,
после действия.

Адресат — участник профиля; у кого аккаунта в чате нет, тому и прежде не писали.
Администратору (получателю или прежнему владельцу) — по умолчанию: интерфейс говорит на
все его аккаунты. Имя устройства и имена сторон — какими они были до действия: так их брал
и прежний текст. Сторону зовут именем её аккаунта в чате, а нет его — именем профиля.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Moved
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users.api import People
from awgbot.proto import events as ev

By = Literal["admin", "owner", "holder"]                 # кто снял устройство


@dataclass(frozen=True)
class Scene:
    """Снимаемое устройство до снятия: оно само, его стороны и кто снимает."""
    device: dict[str, object]
    by: By
    owner: ProfileId
    holder: ProfileId | None
    owner_ref: dict[str, object]
    holder_ref: dict[str, object]


class Say:
    """Слова модуля устройств; сборка без очереди и людей не говорит."""

    def __init__(self, events: Emitter | None, people: People | None) -> None:
        self._events: Final = events
        self._people: Final = people

    def _named(self, profile: ProfileId) -> dict[str, object]:
        people = self._people
        assert people is not None
        return {"id": int(profile), "name": people.label(profile) or str(people.ref(profile)["name"])}

    def scene(self, device: dict[str, object], owner: ProfileId, holder: ProfileId | None, by: By) -> Scene | None:
        """Сцена снятия; сборка, которая людям не говорит, — `None`."""
        if self._events is None or self._people is None:
            return None
        return Scene(device=device, by=by, owner=owner, holder=holder, owner_ref=self._named(owner),
                     holder_ref={} if holder is None else self._named(holder))

    def removed(self, scene: Scene, seats: tuple[int, int] | None) -> None:
        """Снял держатель — владельцу «удалил у себя» с его местами после снятия (`seats` —
        занято и предел); снял администратор или владелец — держателю, если он был."""
        events, people = self._events, self._people
        if events is None or people is None:
            return
        if scene.by == "holder":
            to = people.to(scene.owner, "user")
            if to is not None and seats is not None:
                events.emit(ev.evt_device_removed, "by_holder",
                            {"device": scene.device, "holder": scene.holder_ref, "used": int(seats[0]),
                             "limit": int(seats[1])}, to=[to])
            return
        if scene.holder is None:
            return
        gone = people.to(scene.holder, "holder")
        if gone is None:
            return
        if scene.by == "owner":
            events.emit(ev.evt_device_removed, "by_owner", {"device": scene.device, "owner": scene.owner_ref},
                        to=[gone])
        else:
            events.emit(ev.evt_device_removed, "by_admin", {"device": scene.device}, to=[gone])

    def added(self, profile: ProfileId, device: dict[str, object], used: int, limit: int) -> None:
        """Владельцу — «администратор добавил в твой профиль устройство» с местами после добавления
        (`used` — занято, `limit` — предел). Профиль администратора своё устройство видит на экране."""
        events, people = self._events, self._people
        if events is None or people is None or people.admin(profile):
            return
        to = people.to(profile, "user")
        if to is not None:
            events.emit(ev.evt_device_added, "by_admin",
                        {"profile": people.ref(profile), "device": device, "used": int(used), "limit": int(limit)},
                        to=[to])

    def moved(self, device: dict[str, object], moved: Moved, holder: ProfileId | None) -> None:
        """Получателю — «добавлено» (с местом — «и место под него»), прежнему владельцу —
        «перенесено», прежнему держателю — «устройство передано другому». `holder` —
        держатель до перевода, если он не стал владельцем."""
        events, people = self._events, self._people
        if events is None or people is None:
            return
        rec = moved.recipient
        to_ref = people.ref(rec.profile)
        to = people.to(rec.profile, "user")
        if to is not None:
            fields: dict[str, object] = {"device": device, "to": to_ref, "used": int(rec.used),
                                         "limit": int(rec.limit)}
            # получатель-администратор читает «добавлено», без «Администратор добавил»: роль admin
            if moved.slot_added and people.admin(rec.profile):
                events.emit(ev.evt_device_reassigned, "to_with_slot", fields)
            elif moved.slot_added:
                events.emit(ev.evt_device_reassigned, "to_with_slot", fields, to=[to])
            elif people.admin(rec.profile):
                events.emit(ev.evt_device_reassigned, "to", fields)
            else:
                events.emit(ev.evt_device_reassigned, "to", fields, to=[to])
        donor = moved.donor
        if donor is not None:
            back = people.to(donor.profile, "user")
            if back is not None:
                fields = {"device": device, "to": to_ref, "from": people.ref(donor.profile),
                          "used": int(donor.used), "limit": int(donor.limit)}
                if people.admin(donor.profile):
                    events.emit(ev.evt_device_reassigned, "from", fields)
                else:
                    events.emit(ev.evt_device_reassigned, "from", fields, to=[back])
        if holder is not None:
            gone = people.to(holder, "holder")
            if gone is not None:
                events.emit(ev.evt_device_reassigned, "holder", {"device": device, "to": to_ref}, to=[gone])
