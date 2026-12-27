"""_former.py — прежнее устройство слота после замены другим: отличимое имя и ссылка на него в итоге подключения.

С верного кода прежнее устройство — обычное, с действующими ключами и своим прежним именем, а новое, заведённое кодом,
зовётся «Шлюз N»: в списке стояли бы два одинаковых. Имя прежнему меняет фиксация новых ключей — возврата слота после
неё нет; раньше нельзя: возврат отдаёт слот устройству с его именем. Снять ли его, решает человек: конфигурация
действует, и молча её не удаляют.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices.model import Device
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.join import _rec
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")

NAME_MAX: Final = 64                                     # предел имени устройства (`devices.model.Name`)
_MARK: Final = " (прежнее"                               # закрывается скобкой, со второго — с номером: « (прежнее 2)»


def of(ctx: Ctx, rec: Mapping[str, Json]) -> Device | None:
    """Устройство, которое было шлюзом слота до замены (до первой из недоведённых команд): есть, в слоте не стоит и в
    строке слота — не оно. Новый шлюз, «это же заново», прежнее уже удалено — `None`."""
    prev = _rec.num(_rec.origin(rec), "prev_device")
    row = ctx.store.rows.get(_rec.num(rec, "slot"))
    if not prev or row is None:
        return None
    try:
        got = ctx.devices.get(DeviceId(prev))
    except ApiError:
        return None
    return None if got.gateway or row.device in {int(d.id) for d in ctx.devices.pair(got.id)} else got


def named(name: str, taken: frozenset[str]) -> str:
    """«<имя> (прежнее)» в пределах длины имени; занято — «(прежнее 2)» и далее. Прежняя такая пометка заменяется."""
    head, marked, rest = name.rpartition(_MARK)
    base = head if marked and (rest == ")" or rest[-1:] == ")" and rest[:-1].strip().isdigit()) else name
    n = 1
    while True:
        tail = f"{_MARK})" if n == 1 else f"{_MARK} {n})"
        got = base[:NAME_MAX - len(tail)].rstrip() + tail
        if got not in taken:
            return got
        n += 1


def mark(ctx: Ctx, rec: Mapping[str, Json]) -> None:
    """Дать прежнему устройству отличимое имя. Отказ — строка журнала: сопряжения он не срывает."""
    got = of(ctx, rec)
    if got is None or not got.name:                      # без имени устройство и так отличимо — адресом
        return
    taken = frozenset(d.name for d in ctx.devices.of_profile(got.profile) if d.id != got.id)
    try:
        ctx.devices.rename(got.id, named(got.name, taken))
    except ApiError as e:
        log.warning("slots: прежнее устройство %s слота %s не переименовано: %s", got.id, rec.get("slot"), e)


def ref(ctx: Ctx, rec: Mapping[str, Json]) -> dict[str, object] | None:
    """Ссылка на прежнее устройство для итога подключения."""
    got = of(ctx, rec)
    return None if got is None else {"id": int(got.id), "name": got.name}


__all__ = ["NAME_MAX", "mark", "named", "of", "ref"]
