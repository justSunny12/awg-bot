"""_claim.py — достройка приглашения в транзакции `identity.claim`, в том числе «держатель стал
владельцем».

Держатель становится владельцем: все переданные ему устройства — его, сколько бы мест ни было («3 из 2»
честно), места прежнему владельцу возвращаются, распоряжаться ими он больше не может; пиры в ядре те же.
Профиль-держатель закрывается (личный список адресов — наследнику), его участник остаётся — он и
активирует профиль-цель. К хосту не ходит: наборы доступа через шлюзы сведёт такт маршрутизации,
будимый коммитом. Администратору об активации — по настройке; прежнему владельцу — его места после.
"""
from __future__ import annotations

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.identity.model import CHAT, TARGET_GONE, Claimed
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.people.model import TELL_ACTIVATION
from awgbot.agent.users.model import HAS_ACCESS
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To


def _failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


def _ref(ctx: Ctx, profile: ProfileId) -> dict[str, object]:
    return {"id": int(profile), "name": str(ctx.users.person(profile).name)}


def _device(d: Device) -> dict[str, object]:
    return {"id": int(d.id), "name": str(d.name)}


def _account(ctx: Ctx, claimed: Claimed) -> dict[str, object]:
    """Привязка предъявившего код: актор вызова среди привязок участника; не нашлась — основная
    привязка чата."""
    actor = ctx.actor() or ""
    provider, _, subject = actor.partition(":")
    found = ctx.identity.get(claimed.participant)
    binding = next((b for b in found.bindings if b.provider == provider and b.subject == subject), found.chat)
    if binding is None:
        return {"provider": provider or min(CHAT), "subject": subject or "0", "name": ""}
    out: dict[str, object] = {"provider": str(binding.provider), "subject": str(binding.subject),
                              "name": str(binding.label)}
    if binding.handle:
        out["handle"] = str(binding.handle)
    return out


def complete(ctx: Ctx, claimed: Claimed) -> None:
    target = claimed.target
    if claimed.purpose != "profile" or target is None:
        raise _failed(TARGET_GONE)
    owned = ctx.users.of_participant(claimed.participant)
    if owned.own is not None:
        raise _failed(HAS_ACCESS)
    moved: list[Device] = []
    donor: ProfileId | None = None
    if owned.guest is not None:
        for held in ctx.devices.held(owned.guest):
            ctx.devices.rehome(held.device.id, target)
            moved.append(held.device)
            donor = held.owner.profile
        ctx.users.remove(owned.guest, why="upgraded", heir=target)
    profile = ctx.users.activate(target, claimed.participant)
    if ctx.conf.get(TELL_ACTIVATION):
        fields: dict[str, object] = {"profile": _ref(ctx, target), "account": _account(ctx, claimed)}
        if moved and donor is not None:
            ctx.events.emit(ev.evt_profile_invite_activated, "guest_upgraded",
                            {**fields, "donor": _ref(ctx, donor), "moved": [_device(d) for d in moved],
                             "limit": int(profile.device_limit)})
        else:
            ctx.events.emit(ev.evt_profile_invite_activated, "plain", fields)
    if moved and donor is not None:
        person = ctx.users.person(donor)
        if person.participant is not None and person.reachable:
            seats = ctx.devices.seats(donor)
            ctx.events.emit(ev.evt_profile_guest_upgraded, "",
                            {"profile": _ref(ctx, target), "donor": _ref(ctx, donor),
                             "moved": [_device(d) for d in moved], "used": int(seats.used), "limit": int(seats.limit)},
                            to=[To(role="user", participant=int(person.participant))])


__all__ = ["complete"]
