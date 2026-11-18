"""_friend.py — устройство для друга: устройство, предел трафика и код передачи — одним нажатием.

Половины остаться не должно: ни устройства для передачи без кода, ни устройства сверх предела. Одной
транзакцией это не сделать — новое устройство есть запись и пир в ядре, а служба хоста транзакцией не
откатывается. Поэтому порядок «сначала устройство, потом остальное»; само «остальное» службы хоста не
касается и пишется одной транзакцией, а его отказ убирает устройство тем же путём, каким его снимают, —
без архива и без слов: устройства не было.
"""
from __future__ import annotations

import dataclasses
import logging

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Name
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.people.model import FriendDevice
from awgbot.proto.types import Bytes

log = logging.getLogger("awgbot.agent.people")


def friend_device(ctx: Ctx, profile: ProfileId, name: Name, limit: Bytes) -> FriendDevice:
    device = ctx.devices.add(profile, name)              # его отказы и откаты — в нём: ничего не заведено
    try:
        # предел и код — записи базы, без службы хоста: одной транзакцией, чтобы отказ кода не оставил
        # ни предела, ни строки о его смене в истории модуля трафика
        with ctx.tx():
            if limit:
                ctx.traffic.limit_device_put(device.id, limit)
            issued = ctx.devices.handover(device.id)
    except Exception:
        _undo(ctx, device.id)
        raise                                            # наверх — отказ шага, а не отката
    return FriendDevice(device=dataclasses.replace(device, handover=True), code=issued)


def _undo(ctx: Ctx, device: int) -> None:
    """Пир не снялся — запись остаётся (иначе доступ работал бы без записи, по которой его найти), о ней
    строка журнала."""
    try:
        if ctx.devices.discard(device):
            return
        log.warning("устройство для друга: откат устройства %s не снял пир, запись осталась", device)
    except Exception as e:                               # noqa: BLE001 — наверх идёт отказ шага, а не отката
        log.warning("устройство для друга: откат устройства %s не удался, запись осталась: %s", device, e)


__all__ = ["friend_device"]
