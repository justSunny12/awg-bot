"""_remove.py — снятие устройства: пиры, затем записи со строками соседей.

Порядок с хостом: сначала пиры обеих записей пары — не снялся пир, запись остаётся (иначе доступ
работал бы без записи, по которой его найти); затем одной транзакцией — по каждой записи пары
строки соседей (`Lifecycle.device_leaving`: что убрать у соседей, блокировку адреса в том числе,
решается по каждой записи, а не по той, которой вызвали), коды передачи, снимок и эпизод передачи в
историю, сами записи. Какой бы записью пары ни вызвали — снимается устройство целиком. Соседям пара
видна так: двойник уходит половиной пары (вторая запись ещё есть), первая запись — после разрыва пары,
одна; историю устройства соседи пишут по ней, одной строкой на устройство.

Кто снял — администратор, владелец или держатель — модуль узнаёт по актору вызова: от этого зависит,
кому сказать. Своё устройство администратор снимает как администратор; вызов без актора (свой
процесс) — тоже как администратор.
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices._say import By, Scene, ref
from awgbot.agent.devices.model import GATEWAY, Removed
from awgbot.agent.devices.store import Row
from awgbot.proto.errors import ApiError
from awgbot.proto.types import WgKey

log = logging.getLogger("awgbot.agent")

DELETED: Final = "deleted"                               # причина архива: устройство снято


def _removed(row: Row) -> Removed:
    holder = row["holder_client_id"]
    return Removed(device=int(row["id"]), name=str(row["name"]), profile=int(row["client_id"]),
                   holder=None if holder is None else int(holder))


def who_of(core: Core, profile: ProfileId) -> str | None:
    """Основная привязка чата участника профиля словом (`telegram:<номер>`); нет её — `None`."""
    pid = core.users.person(profile).participant
    if pid is None:
        return None
    try:
        chat = core.identity.get(pid).chat
    except ApiError as e:
        if e.name != "failed":
            raise
        return None
    return None if chat is None else f"{chat.provider}:{chat.subject}"


def _friend(core: Core, rows: list[Row], reason: str) -> None:
    """Эпизод передачи — в историю: код не предъявлен — `pending`; держатель был и известен — `active`.
    Сам код в историю не идёт: в базе — только его хэш у идентичности."""
    head = rows[0]
    holder = head["holder_client_id"]
    if any(core.identity.code_live("holder", int(r["id"])) for r in rows):
        who, status = None, "pending"
    elif holder is not None:
        who = who_of(core, int(holder))
        if who is None:
            return
        status = "active"
    else:
        return
    core.store.friend_archive(int(head["id"]), int(head["client_id"]), who, status, core.clock.moment(), reason)


def drop(core: Core, row: Row, *, archive: str | None, inside: Callable[[], None] | None = None) -> Removed:
    """Снять устройство записи `row` целиком. `archive` — причина архива; `None` — без архива (откат
    только что заведённого). `inside` — что сделать в той же транзакции после снятия записей (слова,
    сигнал «кто я»): откат — ни слов, ни сигнала."""
    peering = core.peering.get()
    lanes = tuple(peering.lanes())
    pair = core.pair(row)
    for rec in pair:
        peering.drop(core.iface(rec["iface"], lanes), WgKey(str(rec["public_key"])))
    with core.store.tx(immediate=True):
        rows = [r for r in (core.store.get(int(p["id"])) for p in pair) if r is not None]
        if not rows:
            return _removed(row)
        # двойник уходит первым, пока пара цела: соседи видят уход половины пары (без строки истории, расход —
        # первой записи); затем пара разрывается, и первая запись уходит как устройство целиком. Иначе обе
        # половины видели бы вторую, и снятое в окне переезда устройство не оставило бы в истории ни строки
        order = sorted(rows, key=lambda r: r["twin_of"] is None)
        for rec in order:
            core.leaving(int(rec["id"]), archive=archive is not None)
            if rec["twin_of"] is not None:
                core.store.put(int(rec["id"]), {"twin_of": None})
        if archive is not None:
            _friend(core, rows, archive)
            core.store.archive(rows[0], core.clock.moment(), archive)
        for rec in rows:
            core.identity.code_drop("holder", int(rec["id"]))
        for rec in order:
            core.store.delete(int(rec["id"]))
        if inside is not None:
            inside()
    return _removed(row)


def forget(core: Core, device: DeviceId) -> Removed | None:
    """Одна запись — без пира, без архива и без слов: вторая запись пары остаётся без ссылки двойника.
    Уходит и она — отдельным вызовом. Так уходят и записи, оставшиеся на погашенном прежнем основном
    интерфейсе: пира снимать негде."""
    with core.store.tx(immediate=True):
        row = core.store.get(device)
        if row is None:
            return None
        core.leaving(device, archive=False)
        core.identity.code_drop("holder", device)
        twin = core.store.twin(device)
        if twin is not None:
            core.store.put(int(twin["id"]), {"twin_of": None})
        core.store.delete(device)
    return _removed(row)


def remover(core: Core, row: Row) -> By:
    who = core.who()
    if who is None:
        return "admin"
    holder = row["holder_client_id"]
    if who.holder is not None and holder is not None and int(holder) == who.holder:
        return "holder"
    if who.profile is not None and who.profile == int(row["client_id"]) and "admin" not in who.roles:
        return "owner"
    return "admin"


def _scene(core: Core, row: Row, by: By) -> Scene:
    holder = row["holder_client_id"]
    return Scene(device=ref(int(row["id"]), str(row["name"])), by=by, owner=core.say.person(int(row["client_id"])),
                 holder=None if holder is None else core.say.person(int(holder)))


def remove(core: Core, device: DeviceId) -> Removed:
    row = core.must(device)
    if row["is_gateway"]:
        raise failed(GATEWAY)
    # кто снимает и как назвать стороны — до снятия: после него записи, по которой это узнать, нет
    scene = _scene(core, row, remover(core, row))
    owner = int(row["client_id"])
    # владельцу, у кого держатель снял устройство, — его места после снятия: предел читается до
    # снятия (после него отказ чтения обернулся бы отказом уже сделанного)
    limit = int(core.users.get(owner).device_limit) if scene.by == "holder" else 0
    show_new = core.relocation.get().state().show_new

    def inside() -> None:
        core.say.removed(scene, core.seat(owner, limit, show_new) if scene.by == "holder" else None)
        if scene.holder is not None:
            core.access.changed(None)
    return drop(core, row, archive=DELETED, inside=inside)


def remove_with_profile(core: Core, device: DeviceId) -> Removed | None:
    row = core.store.get(device)
    if row is None:
        return None                                      # уже снято — удалению профиля не помеха
    if row["is_gateway"]:
        raise failed(GATEWAY)
    scene = _scene(core, row, "admin")

    def inside() -> None:
        core.say.removed(scene, None, with_profile=True)
        if scene.holder is not None:
            core.access.changed(None)
    return drop(core, row, archive=DELETED, inside=inside)


def discard(core: Core, device: DeviceId) -> bool:
    row = core.store.get(device)
    if row is None:
        return True
    try:
        drop(core, row, archive=None)
    except Exception as e:                               # noqa: BLE001 — наверх идёт отказ шага, а не отката
        log.warning("devices: откат устройства %s не удался, запись осталась: %s", device, type(e).__name__)
        return False
    return True


__all__ = ["DELETED", "discard", "drop", "forget", "remove", "remove_with_profile", "remover", "who_of"]
