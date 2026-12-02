"""_device.py — устройство с пределом трафика — одной операцией.

Устройства сверх предела остаться не должно. Одной транзакцией это не сделать — новое устройство есть запись
и пир в ядре, а служба хоста транзакцией не откатывается. Поэтому порядок «сначала устройство, потом предел»;
отказ предела убирает устройство тем же путём, каким его снимают, — без архива и без слов: устройства не было.

Кода передачи операция не выпускает: код показывается один раз, а повтор заведения тем же ключом должен
отдать номер устройства — код выпускает отдельное действие (`devices.handover`).
"""
from __future__ import annotations

import logging

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Device, Name
from awgbot.agent.people._ctx import Ctx
from awgbot.proto.types import Bytes

log = logging.getLogger("awgbot.agent.people")


def device_limited(ctx: Ctx, profile: ProfileId, name: Name, limit: Bytes) -> Device:
    device = ctx.devices.add(profile, name)              # его отказы и откаты — в нём: ничего не заведено
    if not limit:
        return device
    try:
        # предел — запись базы, без службы хоста: своей транзакцией, чтобы его отказ не оставил строки о
        # смене предела в истории модуля трафика
        with ctx.tx():
            ctx.traffic.limit_device_put(device.id, limit)
    except Exception:
        _undo(ctx, device.id)
        raise                                            # наверх — отказ шага, а не отката
    return device


def _undo(ctx: Ctx, device: int) -> None:
    """Пир не снялся — запись остаётся (иначе доступ работал бы без записи, по которой его найти), о ней
    строка журнала."""
    try:
        if ctx.devices.discard(device):
            return
        log.warning("устройство с пределом: откат устройства %s не снял пир, запись осталась", device)
    except Exception as e:                               # noqa: BLE001 — наверх идёт отказ шага, а не отката
        log.warning("устройство с пределом: откат устройства %s не удался, запись осталась: %s", device, e)


__all__ = ["device_limited"]
