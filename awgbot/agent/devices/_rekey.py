"""_rekey.py — перевыпуск ключей устройства.

Ключи меняются в ядре и в базе по очереди, пир за пиром: хост транзакцией не откатывается. Поэтому
всё, что может не удаться, держит снимок прежних ключей, и отказ на втором пире пары (или на
переводе, `_move.py`) возвращает их первому. У каждого пира пары — своя пара ключей: одна на оба
нарушала бы уникальность открытого ключа.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices._twin import NO_IFACE
from awgbot.agent.devices.model import GATEWAY, NO_KEY, Device, Lane
from awgbot.agent.devices.store import Row
from awgbot.agent.kernel import wgkeys
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.types import Addr4, IfName, WgKey, WgPriv

log = logging.getLogger("awgbot.agent")


@dataclass(frozen=True)
class Keys:
    """Прежние ключи записи — чтобы вернуть их, если дальше не вышло."""
    device: DeviceId
    public_key: WgKey
    private_key: str | None
    preshared_key: WgPriv
    address: Addr4
    iface: IfName


def _snapshot(core: Core, rows: list[Row], lanes: tuple[Lane, ...]) -> list[Keys]:
    return [Keys(device=int(r["id"]), public_key=WgKey(str(r["public_key"])), private_key=r["private_key"],
                 preshared_key=WgPriv(str(r["preshared_key"])), address=Addr4(str(r["address"])),
                 iface=core.iface(r["iface"], lanes)) for r in rows]


def restore(core: Core, keys: list[Keys]) -> None:
    """Вернуть прежние ключи: пир в ядре и запись. Пир не вернулся — строка журнала, запись всё
    равно с прежними ключами: расхождение увидит сверка пиров."""
    peering = core.peering.get()
    for k in keys:
        cur = core.store.get(k.device)
        try:
            if cur is not None and str(cur["public_key"]) != k.public_key:
                peering.drop(k.iface, WgKey(str(cur["public_key"])))
            peering.put(k.iface, k.public_key, k.preshared_key, k.address)
        except HostRefused as e:
            log.warning("devices: прежний ключ устройства %s не вернулся: %s", k.device, e)
        with core.store.tx(immediate=True):
            if core.store.get(k.device) is not None:
                core.store.put(k.device, {"public_key": k.public_key, "private_key": k.private_key})


def rekey_pair(core: Core, row: Row) -> list[Keys]:
    """Новые ключи каждой записи пары; ответ — снимок прежних. Хост не принял новый пир — прежний
    возвращается (и уже перевыпущенные записи пары тоже), отказ службы хоста — как есть. Запись пары не на
    интерфейсе, где живут записи устройств (прежний основной после переезда), — `failed{no_iface}` до первого
    вызова порта."""
    peering = core.peering.get()
    pair = core.pair(row)
    lanes = tuple(peering.lanes())
    backup = _snapshot(core, pair, lanes)
    served = {x.name for x in lanes}
    for old in backup:
        if old.iface not in served:
            # новый пир на прежнем основном не родится (отказ `peers` — не отказ хоста, возврат его не ловит):
            # проверка до первого пира, иначе запись пары на новом основном осталась бы с новыми ключами
            raise failed(NO_IFACE, iface=old.iface)
    done: list[int] = []
    for rec, old in zip(pair, backup):
        private, public = wgkeys.keypair()
        try:
            peering.drop(old.iface, old.public_key)
            peering.put(old.iface, public, old.preshared_key, old.address)
        except HostRefused:
            try:
                peering.put(old.iface, old.public_key, old.preshared_key, old.address)
            except HostRefused:
                log.warning("devices: прежний пир устройства %s не вернулся", old.device)
            if done:
                restore(core, [k for k in backup if k.device in done])
            raise
        with core.store.tx(immediate=True):
            core.store.put(int(rec["id"]), {"public_key": public, "private_key": private})
        done.append(int(rec["id"]))
    return backup


def rekey(core: Core, device: DeviceId) -> Device:
    # под замком модуля, как перевод: снимок ключей для возврата не устаревает чужим перевыпуском
    with core.lock:
        row = core.must(device)
        if row["is_gateway"]:
            raise failed(GATEWAY)
        if not row["private_key"]:
            raise failed(NO_KEY)
        rekey_pair(core, row)
        return core.get(device)


__all__ = ["Keys", "rekey", "rekey_pair", "restore"]
