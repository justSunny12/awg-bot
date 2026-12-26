"""told.py — слово о разрешении по итогу: одно сообщение примерно через минуту после последнего касания.

Администратор щёлкает список «кому доступен» — разрешение пишется сразу, а слово откладывается: щелчок туда и
обратно не должен оборачиваться двумя сообщениями человеку, а серия щелчков — их чередой. Отложенное слово —
запись на профиль (ключ `routing_grants_told`): каким разрешение было, когда о нём говорили последний раз, и
срок. Первое касание серии запоминает прежнее, следующие его не трогают и только сдвигают срок.

Такт `routing.grants_told` к сроку сверяет нынешнее разрешение с запомненным: разошлись — событие нынешнему
владельцу и нынешним держателям его переданных устройств (держатель мог смениться за эту минуту), совпали —
молча; запись снимается той же транзакцией, что выпускает событие. Запись лежит в базе, а не в памяти процесса:
перезапуск агента между касанием и сроком слова не теряет и не повторяет — такт на старте доделывает
просроченное и просыпается к ближайшему сроку, а не опросом.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access.roster import Roster, load
from awgbot.agent.routing.store import GRANTS_TOLD
from awgbot.agent.users.model import Person
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import Role, To
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.routing")

JOB: Final = "routing.grants_told"
QUIET_S: Final = 60                      # тишина после последнего касания, после которой говорится итог


@dataclass(frozen=True)
class _Word:
    was: bool | None                     # разрешение, о котором говорили последним; `None` — запись не по форме
    due: datetime | None                 # срок; `None` — не разбирается: судится сразу


def _held(c: Core) -> dict[int, _Word]:
    raw = c.store.get(GRANTS_TOLD)
    try:
        data: Any = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    out: dict[int, _Word] = {}
    for key, item in (data.items() if isinstance(data, dict) else ()):
        try:
            profile = int(key)
        except ValueError:
            continue
        item = item if isinstance(item, dict) else {}
        was = item.get("was")
        try:
            due: datetime | None = c.clock.parse(str(item.get("due") or ""))
        except ValueError:
            due = None
        out[profile] = _Word(was if isinstance(was, bool) else None, due)
    return out


def _write(c: Core, held: dict[int, _Word]) -> None:
    rows = {str(p): {"was": w.was, "due": w.due.isoformat(timespec="seconds")}
            for p, w in sorted(held.items()) if w.was is not None and w.due is not None}
    c.store.put(GRANTS_TOLD, json.dumps(rows, sort_keys=True) if rows else "")


def noted(c: Core, profile: int, was: bool) -> None:
    """Касание разрешения профиля — в транзакции вызывающего: запись серии (прежнее — от первого касания) и срок
    «сейчас + `QUIET_S`»."""
    held = _held(c)
    prev = held.get(int(profile))
    first = was if prev is None or prev.was is None else prev.was
    held[int(profile)] = _Word(first, c.clock.now() + timedelta(seconds=QUIET_S))
    _write(c, held)


def forget(c: Core, profile: int) -> None:
    """Профиль уходит — его запись прочь, в транзакции вызывающего: говорить больше некому."""
    held = _held(c)
    if held.pop(int(profile), None) is not None:
        _write(c, held)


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


def _next(held: dict[int, _Word]) -> Moment | None:
    dues = [w.due for w in held.values() if w.due is not None]
    return Moment(min(dues).isoformat(timespec="seconds")) if dues else None


def tick(c: Core) -> Moment | None:
    """Такт `routing.grants_told`: сказать итог по записям, чей срок вышел; ответ — ближайший оставшийся срок."""
    now = c.clock.now()
    held = _held(c)
    if not any(w.due is None or w.due <= now for w in held.values()):
        return _next(held)
    r = load(c)
    with c.store.tx(immediate=True):
        held = _held(c)                  # касание могло сдвинуть срок между чтением и замком записи
        granted = c.store.granted()
        for p, w in sorted(held.items()):
            if w.due is not None and w.due > now:
                continue
            del held[p]
            allowed = p in granted
            if w.was is None or allowed == w.was:
                continue
            try:
                _say(c, r, p, allowed)
            except ApiError as e:
                # профиля уже нет (ушёл мимо порта) — сказать некому; запись не должна держать такт вечно
                log.warning("routing: слово о разрешении профиля %s не сказано: %s", p, e.name)
        _write(c, held)
    return _next(held)


__all__ = ["JOB", "QUIET_S", "forget", "noted", "tick"]
