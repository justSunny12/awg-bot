"""_profile.py — профиль со сроком и пределом; удаление профиля вместе с устройствами.

Профиль без срока или предела, о которых просили, не остаётся: заведение — одна транзакция, отказ вида
периода отменяет и профиль. Удаление — не одна транзакция: устройства снимаются с хоста по одному, и
осталось хоть одно (пир не снялся) — профиль остаётся: пир без записи работал бы, а найти его было бы не
по чему.
"""
from __future__ import annotations

import logging

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Removed as DeviceRemoved
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.people.model import Kept, Removed
from awgbot.agent.subscription.model import Kind
from awgbot.agent.users.model import SERVICE, DeviceLimit, Name, Profile
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes

log = logging.getLogger("awgbot.agent.people")


def create(ctx: Ctx, name: Name, device_limit: DeviceLimit, kind: Kind | None, traffic_limit: Bytes) -> Profile:
    with ctx.tx():
        created = ctx.users.create(name, device_limit)
        if traffic_limit:
            ctx.traffic.limit_profile_put(created.id, traffic_limit, notify=False)
        ctx.subscription.start(created.id, kind)         # вида нет — его отказ `kind`, профиля нет
    return created


def remove(ctx: Ctx, profile: ProfileId) -> Removed:
    prof = ctx.users.get(profile)                        # нет профиля — его отказ `no_profile`
    if prof.service or prof.admin:
        raise ApiError("failed", {"why": SERVICE})
    kept: list[Kept] = []
    gone: list[DeviceRemoved] = []
    for device in ctx.devices.of_profile(profile):
        try:
            got = ctx.devices.remove_with_profile(device.id)
        except (ApiError, HostRefused) as e:
            # пир остался в ядре — запись о нём нужна; остальные снимаются дальше
            log.warning("удаление профиля %s: устройство %s не снято: %s", profile, device.id, e)
            # имя — из той же записи, по которой шёл цикл: назвать оставшееся клиенту без своего чтения
            kept.append(Kept(device=device.id, name=device.name))
            continue
        if got is not None:
            gone.append(got)
    # снятые сняты в любом случае: их держателям говорит модуль устройств, и при частичном отказе
    if kept:
        # цикл идёт порядком списка профиля (шлюзовые первыми, дальше по времени заведения), а называть
        # оставшиеся принято по номерам: время заведения после перевода часов назад с номерами расходится
        kept.sort(key=lambda k: k.device)
        return Removed(done=False, kept=kept, gone=gone)
    ctx.users.remove(profile)
    return Removed(done=True, kept=[], gone=gone)


__all__ = ["create", "remove"]
