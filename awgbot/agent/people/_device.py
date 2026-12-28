"""_device.py — устройство с пределом трафика — одной операцией.

Устройства сверх предела остаться не должно. Одной транзакцией это не сделать — новое устройство есть запись
и пир в ядре, а служба хоста транзакцией не откатывается. Поэтому предел сначала сверяется правилом записи
предела (`traffic.limit_device_check`) — предел выше профильного не заводит пир, чтобы тут же его снять; затем
«сначала устройство, потом предел». Сверка гонку не закрывает: предел профиля могут понизить между ней и
записью — тогда отказ предела убирает устройство тем же путём, каким его снимают, — без архива и без слов:
устройства не было.

Окно между шагами не закрыто: обрыв процесса после заведения устройства и до записи предела оставляет
устройство без предела. Повтор тем же ключом его не закрывает — ключ, оставшийся «исполняется» от прежнего
процесса, движок повторов отдаёт отказом `failed{interrupted}` и действие второй раз не исполняет; предел
ставится руками (`traffic.limit_device_put`).

Кода передачи операция не выпускает: код показывается один раз, а повтор заведения тем же ключом должен
отдать номер устройства — код выпускает отдельное действие (`devices.handover`).
"""
from __future__ import annotations

import logging

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.users.model import Name
from awgbot.proto.types import Bytes

log = logging.getLogger("awgbot.agent.people")


def device_limited(ctx: Ctx, profile: ProfileId, name: Name, limit: Bytes) -> Device:
    if limit:
        ctx.traffic.limit_device_check(profile, limit)   # отказ здесь — ни записи, ни вызова службы хоста
    device = ctx.devices.add(profile, name)              # его отказы и откаты — в нём: ничего не заведено
    if not limit:
        return device
    try:
        # предел — запись базы, без службы хоста; транзакцию открывает сам `limit_device_put` и отказывает до
        # первой записи — строки о смене предела в истории модуля трафика отказ не оставляет; отказ здесь —
        # предел профиля понизили после сверки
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
