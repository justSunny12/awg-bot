"""_compose.py — составные действия над новым устройством: место под него и устройство для
передачи (имя, предел трафика, код передачи).

Человек делает это одним нажатием, и половины остаться не должно: ни места без устройства,
ни устройства сверх предела, ни устройства для передачи без кода. Одной транзакцией базы
это не сделать — новое устройство есть запись и пир в ядре, а служба хоста транзакцией не
откатывается (и замок записи не держится, пока она отвечает). Поэтому порядок — «сначала
устройство, потом остальное», а отказ остального убирает устройство тем же путём, каким
его снимают: пир, блокировка адреса, запись — только без архива, устройства не было.
Само «остальное» службы хоста не касается и пишется одной транзакцией.

Слово владельцу о месте говорит модуль профилей своей записью — после того как пир встал
и до слова об устройстве: человек читает «место добавлено», затем «устройство добавлено»,
как и прежде, а при отказе не читает ничего.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import TYPE_CHECKING

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices import _handover
from awgbot.agent.devices.model import Lent
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes

if TYPE_CHECKING:
    from awgbot.agent.devices.ops import Devices

# строки журнала — под прежним именем: переезд кода в модуль журнал службы не меняет
log = logging.getLogger("awgbot.services")


def undo(d: Devices, device: DeviceId) -> None:
    """Убрать только что заведённое устройство: следующий шаг составного действия не вышел.
    Пир не снялся — запись остаётся (иначе доступ работал бы без записи, по которой его
    найти), о ней строка в журнал; вызывающий выходит со своим отказом — он о причине."""
    row = d._store.get(device)
    if row is None:
        return
    try:
        d._remove(device, None)
    except Exception as e:                               # noqa: BLE001 — наверх идёт отказ шага, а не отката
        said = " ".join(str(v) for v in (e.data.get("why") or e.name, e.data.get("via")) if v) \
            if isinstance(e, ApiError) else str(e)
        log.warning("add_device: откат устройства %s не удался, запись осталась: %s", device, said)
        return
    if row["routing_on"]:
        # адрес успел попасть в наборы доступа через шлюзы — свести их обратно
        try:
            d._p.routing.sync()
        except Exception as e:                           # noqa: BLE001 — наборы сведёт такт
            log.warning("add_device: наборы доступа через шлюзы после отката устройства %s не сведены: %s",
                        device, e)


def seat(d: Devices, profile: ProfileId, device: DeviceId, notify: bool) -> int:
    """Место под заведённое устройство: предел профиля — занятое вместе с ним (так считал и
    экран: «занято + 1»; считается после записи устройства — два добавления разом не
    запишут один предел на двоих). Ответ — новый предел. Запись не вышла — устройство
    убирается, отказ идёт вызывающему."""
    try:
        return int(d._users.limit_put(profile, d.seats(profile), notify=notify, plain=True).device_limit)
    except Exception:
        undo(d, device)
        raise


def add_handover(d: Devices, profile: ProfileId, name: str, traffic_limit: Bytes) -> Lent:
    device = d.add(profile, name)                        # его отказы и откаты — в нём: ничего не заведено
    try:
        # предел и код — записи базы, без службы хоста: одной транзакцией, чтобы отказ кода не
        # оставил ни предела, ни строки о его смене в истории модуля трафика
        with d._store.tx(immediate=True):
            if traffic_limit:
                if d._limit is None:
                    raise RuntimeError("devices: the traffic limit port is not assembled")
                d._limit(device.id, traffic_limit)
            issued = _handover.handover(d, device.id)
    except Exception:
        undo(d, device.id)
        raise
    return Lent(device=dataclasses.replace(device, handover=True), issued=issued)
