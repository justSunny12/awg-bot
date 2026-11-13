"""_api.py — операции договора маршрутизации над телами модуля: ответы — типами
договора, отказ — `ApiError("failed", {"why": …})` причиной из `model.py`."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

from awgbot.agent.access.model import OWNER, DeviceId, ProfileId
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.routing import _access
from awgbot.agent.routing.model import (BUSY, GATEWAY, GUEST, NO_SLOT, NOT_ALLOWED, SCRIPT, DeviceSwitch,
                                        DomainRefused, DomainsAdded, DomainWhy, RoutingState, Standby, Standing, Tell)
from awgbot.agent.slots.model import SlotId
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def state(r: "Routing") -> RoutingState:
    """Из настроек, кэша самопроверки обвязки, записанного активного и окна замеров."""
    working, why = r.routing_status()
    slots = r.rt_slots()
    active = r.active_gateway(slots)
    switched = r.store.get_state(r._RT_SWITCHED_KEY) or ""
    standby = []
    for g in slots:
        if active is not None and g.id == active.id:
            continue
        standing: Standing = ("unknown" if not r._rt_window(g.id)
                              else "dead" if r._rt_unavailable(g.id) else "alive")
        standby.append(Standby(slot=int(g.id), standing=standing))
    return RoutingState(provisioned=r.routing_provisioned(),
                        enabled=bool(r.p.settings.get_bool("app.routing.enabled", False)),
                        working=bool(working), why=str(why or "")[:200],
                        active=None if active is None else int(active.id),
                        virtual=bool(active is not None and r.p.slots.virtual(active)),
                        switched_at=Moment(switched) if switched else None, standby=standby)


def host_only(r: "Routing") -> None:
    """Обвязка хоста и источники списков — дело основы: прежний слой закрывал их гостевому
    экземпляру подменой на экземпляре сервисов, операция договора идёт мимо неё —
    отказ здесь, до тела (хост не тронут)."""
    if r.p.conf().guest:
        raise failed(GUEST)


def provision(r: "Routing") -> str:
    host_only(r)
    try:
        return r.routing_provision()
    except ServiceError as e:
        raise failed(SCRIPT, detail=str(e)) from None


def switch(r: "Routing", slot: SlotId) -> None:
    """Тело переключения — своё, рукой; слота нет — `no_slot`, замок занят
    автоматом — `busy`, отказ обвязки — `script`."""
    if not any(int(g.id) == int(slot) for g in r.p.slots.gateways()):
        raise failed(NO_SLOT)
    try:
        r.gateway_switch(slot, manual=True)
    except ServiceError as e:
        raise failed(BUSY, detail=str(e)) from None
    except r.p.routing.RoutingError as e:
        raise failed(SCRIPT, detail=str(e)) from None


def profiles_put(r: "Routing", profiles: list[ProfileId], allowed: bool) -> list[Tell]:
    """Тело выдачи — то же, что у прежнего слоя (одна сверка на всех); кому сказать —
    по тем же правилам: владельцу и каждому держателю его переданных устройств."""
    clients = {int(p): r.p.devices.client(p) for p in profiles}
    was = {pid: None if c is None else bool(c.routing_allowed) for pid, c in clients.items()}  # флаг до выдачи
    _access.allow_many(r, profiles, allowed)         # кому сказать — ответом вызывающему, событий тело не выпускает
    what: Literal["granted", "revoked"] = "granted" if allowed else "revoked"
    out: list[Tell] = []
    for pid in clients:
        if was[pid] is None or was[pid] == bool(allowed):
            continue
        own = [d for d in r.p.devices.owned(pid) if not getattr(d, "holder_client_id", None)]
        out.append(Tell(to=pid, what=what, profile=pid, devices=len(own)))
        held: dict[int, int] = {}
        for dev in r.p.devices.lent_out(pid):
            if dev.holder_client_id:
                held[int(dev.holder_client_id)] = held.get(int(dev.holder_client_id), 0) + 1
        out += [Tell(to=h, what=what, profile=pid, devices=n) for h, n in held.items()]
    return out


def _check(r: "Routing", change: DeviceSwitch) -> Any:
    """Устройство переключателя; нет такого — `None` (тело молча пропускает)."""
    dev = r.p.devices.device(change.device)
    if dev is None or not change.on:
        return dev
    if dev.is_gateway:
        raise failed(GATEWAY, device=int(change.device))
    owner = r.p.devices.client(dev.client_id)
    admin = r.admin_profile()
    if owner is None or not (owner.routing_allowed or (admin is not None and owner.id == admin)):
        raise failed(NOT_ALLOWED, device=int(change.device))
    return dev


def device_put(r: "Routing", device: DeviceId, on: bool) -> None:
    _check(r, DeviceSwitch(device=device, on=on))
    r.set_routing_device(device, on)


def devices_put(r: "Routing", changes: list[DeviceSwitch]) -> int:
    for change in changes:
        _check(r, change)
    return r.set_routing_devices({c.device: c.on for c in changes})


def subject_put(r: "Routing", profile: ProfileId, changes: list[DeviceSwitch]) -> int:
    """Пачка переключателей одного субъекта: право на субъект проверила политика по `profile`,
    здесь — что каждое устройство пачки его (своё непереданное или удерживаемое им), до записи.
    Несуществующее устройство пропускается, как в `devices_put`."""
    for change in changes:
        dev = r.p.devices.device(change.device)
        if dev is None:
            continue
        subject = dev.holder_client_id if dev.holder_client_id is not None else dev.client_id
        if int(subject) != int(profile):
            raise ApiError("denied", {"why": OWNER})
    return devices_put(r, changes)


def domains_add(r: "Routing", profile: ProfileId, entries: list[str]) -> DomainsAdded:
    got = r.routing_add_domains(profile, "\n".join(entries))
    return DomainsAdded(added=list(got.added),
                        refused=[DomainRefused(entry=chunk[:253], why=cast(DomainWhy, why))
                                 for chunk, _text, why in got.rejected],
                        over_limit=got.over_limit, limit=got.limit,
                        routed_now=got.routed_now, routed_later=got.routed_later)
