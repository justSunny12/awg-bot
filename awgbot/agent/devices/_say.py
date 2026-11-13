"""_say.py — кому и о чём говорит модуль устройств: снятое устройство — его держателю,
переведённое — получателю, прежнему владельцу и прежнему держателю. Событиями в очередь,
после действия.

Адресат — участник профиля; у кого аккаунта в чате нет, тому и прежде не писали.
Администратору (получателю или прежнему владельцу) — по умолчанию: интерфейс говорит на
все его аккаунты. Имя устройства — каким оно было до действия.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Moved
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users.api import People
from awgbot.proto import events as ev


class Say:
    """Слова модуля устройств; сборка без очереди и людей не говорит."""

    def __init__(self, events: Emitter | None, people: People | None) -> None:
        self._events: Final = events
        self._people: Final = people

    def removed(self, device: dict[str, object], holder: ProfileId | None) -> None:
        """Держателю — «устройство удалено администратором»."""
        events, people = self._events, self._people
        if events is None or people is None or holder is None:
            return
        to = people.to(holder, "holder")
        if to is not None:
            events.emit(ev.evt_device_removed, "by_admin", {"device": device}, to=[to])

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
