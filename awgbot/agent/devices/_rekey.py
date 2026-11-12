"""_rekey.py — перевыпуск ключей устройства и перевод другому владельцу.

Ключи меняются в ядре и в базе по очереди, пир за пиром: сервер транзакцией
не откатывается. Поэтому всё, что может не удаться, держит снимок прежних
ключей, и отказ на втором пире пары или на переводе возвращает их первому.

Перевод несёт и причины блокировки: полученные от прежнего владельца уходят,
нового — ложатся (модуль блокировок); иначе устройство жило бы по подписке
прежнего владельца, а такты этого не выправляют.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices._ports import Refused
from awgbot.agent.devices.model import CORE, GATEWAY, NO_KEY, NO_SEAT, Device, Moved, Seat
from awgbot.agent.devices.store import Row
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, WgKey

if TYPE_CHECKING:
    from awgbot.agent.devices.ops import Devices

# строки журнала — под прежним именем: переезд кода в модуль журнал службы не меняет
log = logging.getLogger("awgbot.services")


@dataclass(frozen=True)
class _Keys:
    """Прежние ключи записи — чтобы вернуть их, если дальше не вышло."""
    device: DeviceId
    public_key: WgKey
    private_key: str | None
    preshared_key: WgKey
    address: Addr4
    iface: IfName


def _failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def _snapshot(d: Devices, row: Row) -> list[_Keys]:
    return [_Keys(device=int(p["id"]), public_key=WgKey(str(p["public_key"])), private_key=p["private_key"],
                  preshared_key=WgKey(str(p["preshared_key"])), address=Addr4(str(p["address"])), iface=d._ifname(p))
            for p in d._pair(row)]


def _restore(d: Devices, keys: list[_Keys]) -> None:
    """Вернуть прежние ключи: пир в ядре и запись. Пир не вернулся — строка в
    журнал, запись всё равно с прежними ключами: сверка пиров увидит расхождение."""
    host = d._p.host
    for k in keys:
        cur = d._store.get(k.device)
        try:
            if cur is not None and str(cur["public_key"]) != k.public_key:
                host.peer_remove(WgKey(str(cur["public_key"])), k.iface)
            host.peer_add(k.public_key, k.preshared_key, k.address, k.iface)
        except Refused as e:
            log.warning("reassign_device: прежний ключ устройства %s не вернулся: %s", k.device, e)
        with d._store.tx():
            d._store.put(k.device, {"public_key": k.public_key, "private_key": k.private_key})
            d._p.rows.rebase(k.device)                   # пир поставлен заново — счётчики с нуля


def _rekey_pair(d: Devices, row: Row) -> list[_Keys]:
    """У каждого пира пары — своя пара ключей (одна на оба нарушала бы
    уникальность открытого ключа). Ответ — снимок прежних ключей."""
    host = d._p.host
    backup = _snapshot(d, row)
    done: list[int] = []
    for peer in d._pair(row):
        private, public = host.keypair()
        iface = d._ifname(peer)
        old, psk, address = WgKey(str(peer["public_key"])), WgKey(str(peer["preshared_key"])), Addr4(str(peer["address"]))
        try:
            host.peer_remove(old, iface)
            host.peer_add(public, psk, address, iface)
        except Refused as e:
            try:
                host.peer_add(old, psk, address, iface)
            except Refused:
                pass
            if done:
                _restore(d, [k for k in backup if k.device in done])
            raise _failed(CORE, via=str(e)) from e
        with d._store.tx():
            d._store.put(int(peer["id"]), {"public_key": public, "private_key": private})
            d._p.rows.rebase(int(peer["id"]))            # новый пир — счётчики ядра с нуля
        done.append(int(peer["id"]))
    return backup


def rekey(d: Devices, device: DeviceId) -> Device:
    row = d._must(device)
    if d._gateway(row):
        raise _failed(GATEWAY)
    if not row["private_key"]:
        raise _failed(NO_KEY)
    _rekey_pair(d, row)
    return d.get(device)


def move(d: Devices, device: DeviceId, profile: ProfileId, add_slot: bool) -> Moved:
    row = d._must(device)
    if d._gateway(row):
        raise _failed(GATEWAY)
    recipient = d._users.get(profile)                    # профиля нет — его отказ `no_profile`
    owner = int(row["client_id"])
    try:
        donor = d._users.get(owner)
    except ApiError:
        donor = None
    holder = None if row["holder_client_id"] is None else int(row["holder_client_id"])
    # Перевыпуск — ВНЕ транзакции перевода: сервер ею не откатывается, и отказ на
    # второй записи пары оставлял бы новый пир при старой базе. Не вышел перевод —
    # прежние ключи возвращаются.
    backup: list[_Keys] = []
    if holder is not None and holder != profile:
        limit = recipient.device_limit
        if limit != 0 and not add_slot and d.seats(profile) >= limit:
            raise _failed(NO_SEAT)
        if not row["private_key"]:
            raise _failed(NO_KEY)
        backup = _rekey_pair(d, row)
    try:
        new_limit, bumped = _move_tx(d, row, profile, add_slot, holder, recipient.device_limit)
    except Exception:
        if backup:
            _restore(d, backup)
        raise
    # причины от прежнего владельца — по новому: вне транзакции перевода, она
    # обращается к службе хоста (закрыть и открыть адрес)
    d._blocks.device_moved(device, [] if donor is None else list(donor.blocked))
    donor_seat = None if donor is None or donor.service else \
        Seat(profile=owner, used=d.seats(owner), limit=donor.device_limit)
    return Moved(device=d.get(device), donor=donor_seat,
                 recipient=Seat(profile=profile, used=d.seats(profile), limit=new_limit), slot_added=bumped,
                 rekeyed=bool(backup), holder=holder if holder not in (None, profile) else None)


def _move_tx(d: Devices, row: Row, profile: ProfileId, add_slot: bool, holder: int | None,
             limit_read: int) -> tuple[int, bool]:
    """Перевод одной транзакцией; ответ — (предел получателя, добавлено ли место)."""
    with d._store.tx(immediate=True):
        # предел — под замком: правка предела между показом кнопки и переводом
        # иначе затиралась бы прочитанным раньше значением
        try:
            limit = d._users.get(profile).device_limit
        except ApiError:
            limit = limit_read
        # «без предела» (0) не трогается: протухшая кнопка «добавить место» не
        # должна превращать его в предел из одного места
        bumped = add_slot and limit != 0
        if bumped:
            limit += 1
            d._users.limit_put(profile, limit)
        elif limit != 0 and d.seats(profile) >= limit:
            raise _failed(NO_SEAT)                       # иначе «3 из 2»
        # Парно: перенеси одну запись — и пара разорвётся между профилями. Держатель
        # снимается всегда: держать можно устройства только одного владельца.
        for peer in d._pair(row):
            d._store.put(int(peer["id"]), {"client_id": profile})
            if holder is not None:
                d._store.put(int(peer["id"]), {"holder_client_id": None})
                d._identity.code_drop("holder", int(peer["id"]))
    return limit, bumped
