"""_add.py — заведение записи устройства: выдача адреса, новое устройство (с местом под него), первое
устройство администратора, пир карантина.

Подсеть интерфейса (`Peering.prefix`) спрашивается у службы хоста до замка выдачи и приходит в выдачу
готовой: срок её чтения замок не держит, и заведение, которому подсеть не нужна (двойник уже есть,
отметка первого устройства уже стоит), её не ждёт. Интерфейса уже нет — отказ `no_iface` тоже до замка.
Под замком остаются занятые адреса конфига (`Peering.occupied`), общий ключ и пир — как в 4.2.0: без
них выдача отдала бы один адрес двоим, и их срок у зависшей службы хоста замок держит.

Порядок с хостом: под замком выдачи адреса — адрес, ключи, затем запись одной транзакцией со
строками соседей (`Lifecycle.device_born`: закрытый профиль — закрытое устройство с первой записи,
адрес закрывается после её коммита, до пира), затем пир. Два добавления разом иначе получили бы
один адрес. Пир не встал — запись и строки соседей убираются второй транзакцией, без архива:
устройства не было; отказ службы хоста уходит как есть.

Места считаются под замком модуля, по профилю, прочитанному под ним (предел — как у перевода): два
добавления разом на последнее место, или добавление вместе с переводом, иначе заняли бы его оба. Первая
проверка — до замка: отказ `no_seat` не ждёт подсети у службы хоста.

Место вместе с устройством — после того, как пир встал: предел считается после записи (два
добавления разом не запишут один предел на двоих), слово о месте уходит раньше слова об
устройстве. Одной транзакцией это не сделать — пир ею не откатывается; место не записалось —
устройство убирается тем же путём, что снятие (`_remove.discard`).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.access.model import ROLE, DeviceId, ProfileId
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices._remove import discard
from awgbot.agent.devices._say import ref
from awgbot.agent.devices.model import (ADDRESS_BUSY, HOLDER, IP_HOST_END, IP_HOST_START, ISSUED, NO_PROFILE,
                                        NO_SEAT, POOL_FULL, RESTART, Device, Lane)
from awgbot.agent.kernel import wgkeys
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, WgKey, WgPriv

log = logging.getLogger("awgbot.agent")

_FIRST: Final = 2                                        # `.1` — у сервера: адреса выдаются не раньше `.2`


def busy(why: str) -> ApiError:
    """Занятость, которая пройдёт сама: повтор под тем же ключом исполнится заново."""
    return ApiError("busy", {"why": why})


def free(core: Core, lane: Lane, prefix: str) -> Addr4:
    """Первый свободный адрес пула интерфейса в подсети `prefix`: заняты записи базы, пиры живого конфига
    (в том числе те, кого в базе нет) и адреса, которым ещё доверяют шлюзы."""
    start = max(int(core.conf.get(IP_HOST_START)), _FIRST)
    end = int(core.conf.get(IP_HOST_END))
    peering = core.peering.get()
    busy = core.store.addresses() | {str(a) for a in peering.occupied(lane.name)} | \
        {str(a) for a in core.reserved.get()()}
    for n in range(start, end + 1):
        candidate = f"{prefix}.{n}"
        if candidate not in busy:
            return Addr4(candidate)
    raise failed(POOL_FULL)


def stored_name(core: Core, iface: str) -> str:
    """Как интерфейс записи лежит в базе: пустое — основной, явное — только не основной. Читается внутри
    транзакции рождения: повышение окна в основные (транзакция `peers`) не встанет между выбором имени и записью."""
    lanes = core.peering.get().lanes()
    return "" if lanes and lanes[0].name == iface else str(iface)


def birth(core: Core, *, profile: ProfileId, name: str, lane: Lane, prefix: str,
          holder: ProfileId | None = None, gateway: bool = False, twin_of: DeviceId | None = None,
          bootstrap: bool = False, main_only: bool = False) -> DeviceId:
    """Запись и пир на интерфейсе `lane` в подсети `prefix`, прочитанной до замка; имя интерфейса в базе —
    `stored_name` в той же транзакции. `bootstrap` — отметка первого устройства администратора ложится той же
    транзакцией и уходит с откатом. `main_only` — полоса взята как основная: перестала ею быть (повышение встало
    между чтением полос и рождением) — `busy{why: restart}`, записи нет."""
    peering = core.peering.get()
    with core.lock:
        address = free(core, lane, prefix)
        private, public = wgkeys.keypair()
        psk = peering.psk(lane.name)
        with core.store.tx(immediate=True):
            stored = stored_name(core, lane.name)
            if main_only and stored:
                # до перезапуска настройки — от уходящего интерфейса: устройство на нём не работало бы
                raise busy(RESTART)
            if not stored and core.relocation.get().state().restart_pending:
                # повышение закоммитило отметку после проверки до замка: запись на основном легла бы без двойника
                # на интерфейс, который погаснет, — его сверка записей уже прошла и этой записи не видела
                raise busy(RESTART)
            device = core.store.insert(profile=profile, name=name, private_key=private, public_key=public,
                                       preshared_key=psk, address=address, iface=stored,
                                       at=core.clock.moment(),
                                       holder=holder, gateway=gateway, twin_of=twin_of)
            if device is None:
                raise failed(ADDRESS_BUSY)
            core.born(device, profile)
            if bootstrap:
                core.store.bootstrap_put(device)
        try:
            peering.put(lane.name, public, psk, address)
        except BaseException:
            _unborn(core, device, bootstrap)
            raise
    return device


def _unborn(core: Core, device: DeviceId, bootstrap: bool) -> None:
    """Пир не встал: записи и строк соседей не было — второй транзакцией, без архива."""
    try:
        with core.store.tx(immediate=True):
            if core.store.get(device) is None:
                return
            core.leaving(device, archive=False)
            core.store.delete(device)
            if bootstrap:
                core.store.bootstrap_drop()
    except Exception:                                    # noqa: BLE001 — наверх идёт отказ пира, а не отката
        log.exception("devices: откат записи %s после отказа пира не удался", device)


def _shown(core: Core, device: DeviceId, open_: bool) -> DeviceId:
    """В окне переезда новое устройство заводится парой, человеку — новый конфиг: отмена переезда
    возвращает людей на старые пиры, и этому было бы не на что вернуться. Двойник не родился —
    строка журнала, его доберёт переезд."""
    if not open_:
        return device
    try:
        return core.relocation.get().twin(device)
    except ApiError as e:
        log.warning("devices: двойник устройства %s не создан: %s", device, e.data.get("why") or e.name)
    except Exception as e:                               # noqa: BLE001 — двойника доберёт переезд
        log.warning("devices: двойник устройства %s не создан: %s", device, type(e).__name__)
    return device


def add(core: Core, profile: ProfileId, name: str, add_slot: bool) -> Device:
    prof = core.users.get(profile)                       # профиля нет — его отказ `no_profile`
    if prof.kind == "guest":
        raise failed(HOLDER)                             # профиль-держатель: своих устройств у него нет
    if add_slot and not core.by_admin():
        # число мест — условие профиля, его правит администратор: владелец себе места не добавляет
        raise ApiError("denied", {"why": ROLE})
    state = core.relocation.get().state()
    if state.restart_pending:
        # до перезапуска настройки — от погашенного интерфейса: устройство родилось бы на нём и не
        # работало бы ни секунды
        raise busy(RESTART)
    limit = 0 if prof.service else int(prof.device_limit)
    if not add_slot and limit != 0 and core.store.count(profile, state.show_new) >= limit:
        raise failed(NO_SEAT)
    peering = core.peering.get()
    lane = peering.lanes()[0]
    prefix = peering.prefix(lane.name)
    with core.lock:
        fresh = core.users.get(profile)
        limit = 0 if fresh.service else int(fresh.device_limit)
        full = limit != 0 and core.store.count(profile, state.show_new) >= limit
        if full and not add_slot:
            raise failed(NO_SEAT)
        device = birth(core, profile=profile, name=name, lane=lane, prefix=prefix, main_only=True)
        if full:
            try:
                limit = int(core.users.limit_raise(profile, core.store.count(profile, state.show_new),
                                                   notify=True))
            except BaseException:
                discard(core, device)
                raise
    got = core.get(_shown(core, device, state.open))
    if not prof.service and core.by_admin():
        core.say.added(core.say.person(profile), ref(got.id, got.name), core.store.count(profile, state.show_new),
                       limit)
    return got


def admin_device(core: Core, again: bool) -> Device:
    prof = core.users.admin()
    if prof is None:
        raise failed(NO_PROFILE)
    state = core.relocation.get().state()
    peering = core.peering.get()
    asked: tuple[str, str] | None = None                 # (интерфейс, его подсеть), прочитанные вне замка
    while True:
        with core.lock:
            mark = core.store.bootstrap()
            if mark is not None:
                row = core.store.get(mark) if mark else None
                if again and row is not None:
                    pair = core.pair(row)
                    view = core.view()
                    shown = next((d for d in (core.device(r, view) for r in pair) if d.visible), None)
                    return shown if shown is not None else core.device(row, view)
                raise failed(ISSUED)
            if core.store.owner_records(prof.id):
                # отметки не было, а устройства у профиля есть: выдано, номер не известен
                with core.store.tx(immediate=True):
                    core.store.bootstrap_put(0)
                raise failed(ISSUED)
            lane = peering.lanes()[0]
            if asked is not None and asked[0] == lane.name:
                # полоса взята как основная: повышение, вставшее до транзакции рождения, — ожидание перезапуска
                device = birth(core, profile=prof.id, name="", lane=lane, prefix=asked[1], bootstrap=True,
                               main_only=True)
                break
        # выдавать нужно, а подсети нет: спросить её вне замка и пройти проверки заново
        asked = (lane.name, peering.prefix(lane.name))
    return core.get(_shown(core, device, state.open))


def quarantine(core: Core, public_key: WgKey, preshared_key: WgPriv, address: Addr4,
               iface: IfName) -> DeviceId | None:
    service = core.users.service()
    with core.store.tx(immediate=True):
        if core.store.by_address(str(address)) is not None:
            return None                                  # адрес за записью устройства — решает сверка пиров
        stored = stored_name(core, iface)
        device = core.store.insert(profile=service, name="", private_key=None, public_key=public_key,
                                   preshared_key=preshared_key, address=address, iface=stored, at=core.clock.moment())
        if device is None:
            return None                                  # ключ или адрес уже за записью — решает сверка пиров
        core.born(device, service)
        return device


__all__ = ["add", "admin_device", "birth", "free", "quarantine", "stored_name"]
