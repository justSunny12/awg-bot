"""grants.py — разрешение администратора профилям.

Выдача включает доступ на ВСЕХ устройствах профиля сразу (переданных тоже, кроме слотов шлюзов): человеку
обещано «включено для всех твоих устройств». Отзыв переключателей не трогает: он гасит действие, а не
разрушает настройку. Профиль, у которого разрешение уже такое, не трогается вовсе — ни устройства, ни слова,
ни сверка. Пачка — одна сверка на всех (одна сверка — один перезапуск резолвера, а не по одному на профиль).
О смене — владельцу и каждому держателю его переданных устройств, по разу, одной записью с разрешением.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.access.model import ProfileId
from awgbot.agent.routing import sync
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access.roster import Roster, load
from awgbot.agent.routing.model import Changed, Grant
from awgbot.agent.users.model import Person
from awgbot.proto import events as ev
from awgbot.proto.eventq import Role, To
from awgbot.proto.errors import ApiError

PAGE = 200


def _grant(r: Roster, profile: int) -> Grant:
    implied = r.admin is not None and int(profile) == r.admin
    return Grant(profile=ProfileId(int(profile)), allowed=int(profile) in r.granted, implied=implied)


def grants(c: Core) -> list[Grant]:
    r = load(c)
    out: list[Grant] = []
    after = 0
    while True:
        page = c.users.list("name", after, PAGE)
        out += [_grant(r, int(p.id)) for p in page.items if not p.service]
        if page.next is None:
            return out
        after = int(page.next)


def grant(c: Core, profile: ProfileId) -> Grant:
    c.users.get(profile)                                 # нет профиля — его отказ
    return _grant(load(c), int(profile))


def _to(person: Person, role: Role) -> To | None:
    if not person.reachable or person.participant is None:
        return None
    return To(role=role, participant=int(person.participant))


def _say(c: Core, r: Roster, profile: int, allowed: bool) -> None:
    owner = c.users.person(ProfileId(profile))
    fields: dict[str, Any] = {"profile": {"id": int(profile), "name": str(owner.name)}}
    if owner.label:
        fields["owner"] = {"id": int(profile), "name": str(owner.label)}
    to: list[To] = []
    first = _to(owner, "user")
    if first is not None:
        to.append(first)
    seen: set[int] = set()
    for d in r.lent(profile):
        holder = int(d.holder or 0)
        if not holder or holder in seen:
            continue
        seen.add(holder)
        got = _to(c.users.person(ProfileId(holder)), "holder")
        if got is not None and got not in to:
            to.append(got)
    if to:
        c.events.emit(ev.evt_regionalRouting_access_granted if allowed else ev.evt_regionalRouting_access_revoked,
                      "", fields, to=to)


def grants_put(c: Core, profiles: list[ProfileId], allowed: bool) -> Changed:
    r = load(c)
    changed: list[ProfileId] = []
    with c.store.tx():
        for p in dict.fromkeys(int(x) for x in profiles):
            try:
                c.users.get(ProfileId(p))
            except ApiError:
                continue                                 # профиля нет — пропустить, как прежде
            if (p in r.granted) == bool(allowed):
                continue
            if allowed:
                c.store.grant_put(p, c.clock.moment())
                for d in r.devices:
                    if int(d.profile) == p and not d.gateway:
                        c.store.switch_put(int(d.id), True)
            else:
                c.store.grant_drop(p)
            changed.append(ProfileId(p))
            _say(c, r, p, allowed)
    if changed:
        sync.reconcile(c)
    return Changed(profiles=changed)


__all__ = ["grant", "grants", "grants_put"]
