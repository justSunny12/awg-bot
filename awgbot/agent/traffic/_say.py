"""_say.py — кому и о чём говорит модуль трафика: слова такта пределов, месячного сброса
и правки предела профиля — событиями в очередь, после записи.

Адресат — участник профиля или держателя устройства; у кого аккаунта в чате нет, тому и
прежде не писали; администратору — по умолчанию. Слова — шаблоны интерфейса: здесь только
имя события, вариант и поля.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.traffic import _bonus
from awgbot.agent.traffic.model import Tell
from awgbot.agent.traffic.store import Store
from awgbot.agent.users.api import People
from awgbot.proto import events as ev
from awgbot.render import timeutil

# о чём говорится какой стороне (прочие слова этой стороне — молча, как прежде)
_SAID: Final = {
    "admin": ("admin_device_over", "admin_profile_over", "bonus", "profile_over", "profile_limit_off"),
    "holder": ("device_over", "profile_over", "profile_limit_off", "device_warn"),
    "owner": ("device_over", "device_warn", "bonus", "profile_over", "profile_limit_off", "profile_warn"),
}


def _month_end() -> str:
    """1-е число следующего месяца в поясе показа — до него приостановлен доступ и до
    него действует добавка."""
    n = timeutil.now().astimezone(timeutil.TZ)
    year, month = (n.year + 1, 1) if n.month == 12 else (n.year, n.month + 1)
    return timeutil.to_iso(datetime(year, month, 1, tzinfo=timeutil.TZ))


class Say:
    """Слова модуля трафика; сборка без очереди и людей не говорит."""

    def __init__(self, store: Store, events: Emitter | None, people: People | None) -> None:
        self._store: Final = store
        self._events: Final = events
        self._people: Final = people

    def limits(self, tells: list[Tell], bonus: object) -> None:
        """Слова такта пределов; `bonus` — запись добавки из настроек на момент такта."""
        if self._events is None or self._people is None:
            return
        until, at = _month_end(), timeutil.now_iso()
        for t in tells:
            if t.what in _SAID.get(t.to, ()):
                self._limit(t, until, at, bonus)

    def _limit(self, t: Tell, until: str, at: str, bonus: object) -> None:
        events, people = self._events, self._people
        assert events is not None and people is not None
        dev = people.device(t.device) if t.device is not None else None
        fields: dict[str, object] = {"profile": people.ref(t.profile)}
        if dev is not None:
            fields["device"] = {"id": int(dev.id), "name": str(dev.name)}
        if t.what in ("device_warn", "profile_warn"):
            fields["percent"] = int(t.percent or 0)
        else:
            fields.update(until=until, at=at)
        if t.what == "bonus":
            spec = _bonus.current(bonus)
            # предел профиля модуль называет только администратору; владельцу — тот же предел из профиля
            if t.limit is not None:
                limit = int(t.limit)
            else:
                quota = self._store.quota(t.profile)
                limit = quota.limit if quota is not None else 0
            fields.update(amount=int(t.amount or 0), limit=int(limit or 0), bonus_kind=spec.kind,
                          bonus_pct=int(spec.pct), bonus_cap=int(spec.cap))
        if t.to == "admin":
            self._admin(t, fields)
            return
        if t.to == "holder":
            to = None if dev is None or dev.holder is None else people.to(dev.holder, "holder")
            handed = False
        else:
            to = people.to(t.profile, "user")
            # переданное устройство — владельцу с пометкой о держателе (у держателя есть аккаунт в чате)
            handed = (t.what == "device_over" and dev is not None and dev.holder is not None
                      and people.to(dev.holder, "holder") is not None)
        if to is None:
            return
        if t.what == "device_over" and handed:
            events.emit(ev.evt_traffic_quota_exceeded, "handed_device", fields, to=[to])
        elif t.what == "device_over":
            events.emit(ev.evt_traffic_quota_exceeded, "device", fields, to=[to])
        elif t.what == "profile_over":
            events.emit(ev.evt_traffic_quota_exceeded, "profile", fields, to=[to])
        elif t.what == "profile_limit_off":
            events.emit(ev.evt_traffic_quota_exceeded, "profile_no_bonus", fields, to=[to])
        elif t.what == "device_warn":
            events.emit(ev.evt_traffic_quota_warning, "device", fields, to=[to])
        elif t.what == "profile_warn":
            events.emit(ev.evt_traffic_quota_warning, "profile", fields, to=[to])
        elif t.what == "bonus":
            events.emit(ev.evt_traffic_bonus_granted, "", fields, to=[to])

    def _admin(self, t: Tell, fields: dict[str, object]) -> None:
        events = self._events
        assert events is not None
        if t.what == "admin_device_over":
            events.emit(ev.evt_traffic_quota_exceeded, "admin_device", fields)
        elif t.what == "admin_profile_over":
            events.emit(ev.evt_traffic_quota_exceeded, "admin_profile", fields)
        elif t.what == "profile_over":
            events.emit(ev.evt_traffic_quota_exceeded, "profile", fields)
        elif t.what == "profile_limit_off":
            events.emit(ev.evt_traffic_quota_exceeded, "profile_no_bonus", fields)
        elif t.what == "bonus":
            events.emit(ev.evt_traffic_bonus_granted, "", fields)

    def reset(self, tells: list[Tell]) -> None:
        """О месячном сбросе: владельцу — предел профиля и свои устройства с пределом,
        держателю — переданные ему устройства с пределом."""
        events, people = self._events, self._people
        if events is None or people is None:
            return
        for t in tells:
            devs = [d for d in (people.device(i) for i in t.devices) if d is not None]
            limits = self._store.counters(d.id for d in devs)
            fields: dict[str, object] = {
                "devices": [{"id": int(d.id), "name": str(d.name)} for d in devs],
                "device_limits": [int(limits[d.id].limit) if d.id in limits else 0 for d in devs]}
            if t.to == "owner":
                to = people.to(t.profile, "user")
                if to is not None:
                    fields.update(profile=people.ref(t.profile), limit=int(t.limit or 0))
                    events.emit(ev.evt_traffic_month_reset, "", fields, to=[to])
            elif devs and devs[0].holder is not None:
                to = people.to(devs[0].holder, "holder")
                if to is not None:
                    events.emit(ev.evt_traffic_month_reset, "", fields, to=[to])

    def terms(self, profile: ProfileId, name: str, before: int, after: int) -> None:
        """«Изменён предел трафика» владельцу — после записи; профилю администратора не
        говорится (правку он видит на экране)."""
        events, people = self._events, self._people
        if events is None or people is None or people.admin(profile):
            return
        to = people.to(profile, "user")
        if to is None:
            return
        events.emit(ev.evt_profile_terms_changed, "traffic_limit",
                    {"profile": {"id": int(profile), "name": name}, "before": before, "after": after}, to=[to])
