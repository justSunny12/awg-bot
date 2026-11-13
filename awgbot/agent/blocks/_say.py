"""_say.py — кому и о чём говорит модуль блокировок: слова ручной блокировки и её снятия
(`Tell`) — событиями в очередь, после действия.

Имена в полях — какими они были до действия (их читает сцена до записи): так их брал и
прежний текст. Адресат — участник профиля-адресата в роли владельца или держателя; у кого
аккаунта в чате нет, тому и прежде не писали. Нажавшему о его же действии не говорят —
это решает модуль, вычёркивая его из `tell`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Tell
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users.api import People
from awgbot.proto import events as ev
from awgbot.proto.eventq import To


@dataclass(frozen=True)
class Seen:
    """Устройство до действия: ссылка на него и на его стороны."""
    device: dict[str, object]
    owner: dict[str, object]
    holder: dict[str, object]
    holder_id: ProfileId | None


class Say:
    """Сцена и слова модуля блокировок; сборка без очереди и людей не говорит."""

    def __init__(self, events: Emitter | None, people: People | None) -> None:
        self._events: Final = events
        self._people: Final = people

    def seen(self, device: DeviceId) -> Seen | None:
        people = self._people
        if self._events is None or people is None:
            return None
        dev = people.device(device)
        if dev is None:
            return None
        owner = people.ref(dev.profile)
        holder: dict[str, object] = {"id": int(dev.holder or 0), "name": ""}
        if dev.holder is not None:
            # держателя зовут именем его аккаунта в чате, а нет его — именем профиля
            holder["name"] = people.label(dev.holder) or str(people.ref(dev.holder)["name"])
        return Seen(device={"id": int(dev.id), "name": str(dev.name)}, owner=owner, holder=holder,
                    holder_id=dev.holder)

    def _to(self, t: Tell) -> To | None:
        assert self._people is not None
        return self._people.to(t.to, "holder" if t.side == "holder" else "user")

    def device(self, tells: list[Tell], seen: Seen | None, *, blocked: bool, by_admin: bool) -> None:
        """Слова об устройстве. `by_admin` — «администратором» говорится, только когда
        нажал человек (у действия есть актор), и не на своём устройстве."""
        events = self._events
        if events is None or seen is None:
            return
        for t in tells:
            to = self._to(t)
            if to is None:
                continue
            fields: dict[str, object] = {"profile": seen.owner, "device": seen.device}
            if t.by == "holder" and t.side == "owner":
                fields["holder"] = seen.holder           # владельцу — кто из держателей
            if blocked and t.by == "admin":
                events.emit(ev.evt_profile_blocked, "device_by_admin", {**fields, "by_admin": by_admin}, to=[to])
            elif blocked and t.by == "owner":
                events.emit(ev.evt_profile_blocked, "device_by_owner", fields, to=[to])
            elif blocked:
                events.emit(ev.evt_profile_blocked, "device_by_holder", fields, to=[to])
            elif t.by == "holder":
                events.emit(ev.evt_profile_unblocked, "device_by_holder", fields, to=[to])
            else:
                events.emit(ev.evt_profile_unblocked, "device", fields, to=[to])

    def lent(self, profile: ProfileId, devices: list[DeviceId]) -> tuple[dict[str, object], dict[int, Seen]]:
        """Профиль и его переданные устройства до действия."""
        people = self._people
        if self._events is None or people is None:
            return {}, {}
        seen = {int(d): s for d in devices if (s := self.seen(d)) is not None and s.holder_id is not None}
        return people.ref(profile), seen

    def profile(self, tells: list[Tell], profile: dict[str, object], lent: dict[int, Seen], *,
                blocked: bool) -> None:
        """Слова о профиле: владельцу и держателям его устройств."""
        events = self._events
        if events is None or not profile:
            return
        for t in tells:
            fields: dict[str, object] = {"profile": profile}
            if t.side != "owner":
                dev = lent.get(int(t.device or 0))
                if dev is None or dev.holder_id != t.to:
                    continue
                fields["device"] = dev.device
            to = self._to(t)
            if to is None:
                continue
            if blocked:
                events.emit(ev.evt_profile_blocked, "profile_by_admin", fields, to=[to])
            else:
                events.emit(ev.evt_profile_unblocked, "profile", fields, to=[to])
