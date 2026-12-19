"""subject.py — доступ глазами профиля и переключатели устройств.

Чтения — из базы и памяти, без хоста (состояние обвязки — по памяти самопроверки, которую набирает
шаг старта; памяти ещё нет — доступа нет). Переключатель ПАРНЫЙ: в окне переезда человек видит и щёлкает двойника, а его трафик
до переимпорта идёт со старого адреса — тронь одну строку, и тумблер перестанет делать что-либо. Пачка
проверяется целиком до записи и применяется одной сверкой наборов.
"""
from __future__ import annotations

from typing import Literal

from awgbot.agent.access.model import OWNER, DeviceId, ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.routing import deploy, engine, sync
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access.roster import Roster, load
from awgbot.agent.routing.model import GATEWAY, NO_DEVICE, NOT_ALLOWED, DeviceSwitch, Subject, SubjectState, Switch
from awgbot.proto.errors import ApiError


# обвязка для всех субъектов сразу: off — выключена, не развёрнута, разворачивается или самопроверку не узнать;
# broken — самопроверка не прошла; ok — прошла
Layer = Literal["off", "broken", "ok"]


def layer(c: Core) -> Layer:
    """Обвязка по памяти самопроверки: к хосту чтение не ходит, памяти нет (шаг старта её ещё не набрал) — `off`."""
    memo = c.mem.selfcheck
    if not c.on() or c.slots.base_link() is None or memo is None:
        return "off"
    passed, code, _net = memo[0]
    if passed:
        return "ok"
    return "off" if code == "unknown" or engine.deploying(c, deploy.running(c)) else "broken"


def switch_of(r: Roster, d: Device) -> Switch:
    return Switch(device=DeviceId(int(d.id)), on=r.value(d), owner=ProfileId(int(d.profile)), held=d.holder is not None,
                  allowed=r.allowed(d.profile), gateway=bool(d.gateway))


def state_of(r: Roster, profile: int, at: Layer, passes: bool) -> SubjectState:
    """«Проходит ли трафик» — то же определение, что у администратора, поэтому оба видят одно."""
    if at == "off" or not r.allowed_for(profile):
        return "off"
    if at == "broken":
        return "broken"
    return "up" if passes else "down"


def subject_of(c: Core, r: Roster, profile: int, at: Layer, passes: bool) -> Subject:
    rows = r.subject_devices(profile)
    switches = [switch_of(r, d) for d in rows]
    return Subject(profile=ProfileId(int(profile)), state=state_of(r, profile, at, passes), devices=switches,
                   lent=[DeviceId(int(d.id)) for d in r.lent(profile)], on=sum(1 for s in switches if s.on),
                   total=len(switches))


def subject(c: Core, profile: ProfileId) -> Subject:
    return subject_of(c, load(c), int(profile), layer(c), engine.passing(c))


def subjects(c: Core) -> list[Subject]:
    r = load(c)
    at, passes = layer(c), engine.passing(c)
    return [subject_of(c, r, p, at, passes) for p in r.subjects()]


def device(c: Core, dev: DeviceId) -> Switch:
    r = load(c)
    d = r.find(int(dev))
    if d is None:
        raise ApiError("failed", {"why": NO_DEVICE})
    return switch_of(r, d)


def subject_put(c: Core, profile: ProfileId, changes: list[DeviceSwitch]) -> int:
    r = load(c)
    todo: list[tuple[Device, bool]] = []
    for ch in changes:
        d = r.find(int(ch.device))
        if d is None:
            continue                                     # несуществующее — пропускается
        if r.subject_of(d) != int(profile):
            raise ApiError("denied", {"why": OWNER})
        if ch.on and d.gateway:
            raise ApiError("failed", {"why": GATEWAY, "device": int(ch.device)})
        if ch.on and not r.allowed(d.profile):
            raise ApiError("failed", {"why": NOT_ALLOWED, "device": int(ch.device)})
        todo.append((d, bool(ch.on)))
    n = 0
    with c.store.tx():
        for d, on in todo:
            if r.value(d) == on and int(d.id) in r.switches:
                continue
            for one in r.pair_of(d):
                c.store.switch_put(int(one.id), on)
            if r.value(d) != on:
                n += 1
    if n:
        sync.reconcile(c)
    return n


__all__ = ["device", "layer", "subject", "subject_put", "subjects", "switch_of"]
