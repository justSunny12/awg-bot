"""_twin.py — пара переезда: вторая запись устройства на интерфейсе окна переезда, её отмена и финал.

Двойник — копия устройства по всему, кроме транспорта: свои ключи и адрес из подсети нового
интерфейса, те же владелец, держатель, имя, признак слота. Каждая неперенесённая черта — молчаливая
регрессия: человек подключается, всё «работает», и только потом выясняется, что друг потерял доступ.
Живой код передачи остаётся за первой записью (его переносит модуль переезда); на финале, когда первая
запись уходит, код, если он ещё у неё, переходит к двойнику — ссылка у человека прежняя.

Порядок с хостом — как у заведения и снятия: двойник — запись, затем пир (не встал — запись прочь);
отмена и финал — пир, затем записи со строками соседей (не снялся пир — записи остаются).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices._add import birth
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices.store import Row
from awgbot.proto.types import IfName, WgKey

MIGRATION: Final = "migration"                           # причина архива записи, снятой переездом
NO_IFACE: Final = "no_iface"                             # как отказ `peers`: интерфейса окна уже нет


def twin_add(core: Core, device: DeviceId, iface: IfName) -> DeviceId:
    peering = core.peering.get()
    prefix: str | None = None                            # подсеть интерфейса окна, прочитанная вне замка
    while True:
        with core.lock:
            row = core.must(device)
            origin = row if row["twin_of"] is None else (core.store.get(int(row["twin_of"])) or row)
            have = core.store.twin(int(origin["id"]))
            if have is not None:
                return int(have["id"])
            lanes = list(peering.lanes())
            lane = next((x for x in lanes if x.name == iface), None)
            if lane is None and prefix is not None:
                # окно сняли, пока читалась его подсеть: тот же отказ, что дало бы само чтение после снятия
                raise failed(NO_IFACE, iface=iface)
            if lane is None:
                raise RuntimeError(f"интерфейса {iface} нет среди интерфейсов устройств")
            if prefix is not None:
                holder = origin["holder_client_id"]
                return birth(core, profile=int(origin["client_id"]), name=str(origin["name"]), lane=lane,
                             prefix=prefix, stored="" if lane == lanes[0] else str(iface),
                             holder=None if holder is None else int(holder), gateway=bool(origin["is_gateway"]),
                             twin_of=int(origin["id"]))
        # двойник нужен, а подсети нет: срок чтения службы хоста замок выдачи не держит — спросить вне
        # замка и пройти проверки заново
        prefix = peering.prefix(iface)


def _split(core: Core, device: DeviceId) -> tuple[Row, Row] | None:
    """(первая запись, двойник); пары нет — `None`."""
    row = core.store.get(device)
    if row is None:
        return None
    pair = core.pair(row)
    if len(pair) < 2:
        return None
    first, second = pair
    return (second, first) if first["twin_of"] is not None else (first, second)


def _unpeer(core: Core, rec: Row) -> None:
    peering = core.peering.get()
    peering.drop(core.iface(rec["iface"], tuple(peering.lanes())), WgKey(str(rec["public_key"])))


def twin_drop(core: Core, device: DeviceId) -> bool:
    found = _split(core, device)
    if found is None:
        return False
    origin, twin = found
    _unpeer(core, twin)
    with core.store.tx(immediate=True):
        if core.store.get(int(twin["id"])) is None:
            return True
        core.leaving(int(twin["id"]), archive=True)
        # код передачи, выданный в окне, лежит на двойнике (человеку видна она): ссылка у человека не умирает
        core.identity.code_retarget("holder", int(twin["id"]), int(origin["id"]))
        core.store.archive(twin, core.clock.moment(), MIGRATION)
        core.store.delete(int(twin["id"]))
    return True


def twin_keep(core: Core, device: DeviceId) -> bool:
    found = _split(core, device)
    if found is None:
        return False
    origin, twin = found
    _unpeer(core, origin)
    with core.store.tx(immediate=True):
        if core.store.get(int(origin["id"])) is None:
            return True
        core.leaving(int(origin["id"]), archive=True)
        if core.identity.code_live("holder", int(twin["id"])):
            core.identity.code_drop("holder", int(origin["id"]))        # выданный в окне код новее
        else:
            core.identity.code_retarget("holder", int(origin["id"]), int(twin["id"]))
        core.store.archive(origin, core.clock.moment(), MIGRATION)
        core.store.delete(int(origin["id"]))
        # двойник — единственная запись. Интерфейс остаётся названным: до повышения окна в основные пустое
        # поле указало бы на прежний основной; пустым его делает `iface_promoted`
        core.store.put(int(twin["id"]), {"twin_of": None})
    return True


def iface_promoted(core: Core, old: IfName, new: IfName) -> int:
    """Зовёт только `peers.iface_promote` в своей транзакции — эта рамка вложена в его коммит. Не
    идемпотентна (второй вызов переименовал бы уже основных); второго не бывает: повышение требует окна."""
    with core.store.tx(immediate=True):
        return core.store.iface_promoted(str(old), str(new))


__all__ = ["MIGRATION", "iface_promoted", "twin_add", "twin_drop", "twin_keep"]
