"""_move.py — перевод устройства другому владельцу и переход к держателю, ставшему владельцем.

Перевод — парно: перенеси одну запись, и пара разорвётся между профилями. Держатель снимается всегда:
держать можно устройства только одного владельца. Было у держателя, и он не новый владелец, — ключи
перевыпускаются до перевода (вне его транзакции: хост ею не откатывается), не вышел перевод —
возвращаются прежние. Перевод, место и строки соседей по новому владельцу (`Lifecycle.device_moved`:
причины от прежнего уходят, нового — ложатся) — одна транзакция.

Перевод целиком — под замком модуля: два перевода одного устройства разом иначе оба решали бы по строке,
прочитанной до чужого, и отказ второго возвращал бы ключи по снимку, снятому до первого, — устройству
достался бы ключ прежнего держателя. Под замок не идут предъявление кода передачи и переход к держателю
(`_handover.claimed`, `rehome`): они идут в транзакции `identity.claim`, и замок там встал бы навстречу
замку базы. Их ловит сверка строки в транзакции перевода: сменились владелец, держатель или признак
шлюза — `stale`, ничего не тронуто.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices._rekey import Keys, rekey_pair, restore
from awgbot.agent.devices._say import ref
from awgbot.agent.devices._twin import NO_IFACE
from awgbot.agent.devices.model import GATEWAY, HOLDER, NO_KEY, NO_SEAT, OWN_DEVICE, Moved
from awgbot.agent.devices.store import Row
from awgbot.agent.users.model import Profile
from awgbot.proto.errors import ApiError


def _profile(core: Core, owner: ProfileId) -> Profile | None:
    try:
        return core.users.get(owner)
    except ApiError as e:
        if e.name != "failed":
            raise
        return None


def _sides(row: Row) -> tuple[int, int | None, bool]:
    holder = row["holder_client_id"]
    return int(row["client_id"]), None if holder is None else int(holder), bool(row["is_gateway"])


def _same(now: Row, was: Row, profile: ProfileId) -> None:
    """Строка не сменилась с первого чтения; иначе — «уже его» или `stale`."""
    if int(now["client_id"]) == int(profile):
        raise failed(OWN_DEVICE)
    if _sides(now) != _sides(was):
        raise ApiError("stale")                          # код предъявлен или держатель стал владельцем


def _served(core: Core, rows: list[Row]) -> None:
    """Запись пары не на интерфейсе, где живут записи устройств (прежний основной после переезда), — `no_iface`:
    она погаснет вместе с интерфейсом, и человеку её не отдают. В транзакции перевода: повышение, вставшее после
    первого чтения строки, переименовывает записи своей транзакцией — здесь видно уже итоговое имя."""
    lanes = tuple(core.peering.get().lanes())
    served = {x.name for x in lanes}
    for rec in rows:
        iface = core.iface(rec["iface"], lanes)
        if iface not in served:
            raise failed(NO_IFACE, iface=iface)


def move(core: Core, device: DeviceId, profile: ProfileId, add_slot: bool) -> Moved:
    with core.lock:
        return _move(core, device, profile, add_slot)


def _move(core: Core, device: DeviceId, profile: ProfileId, add_slot: bool) -> Moved:
    row = core.must(device)
    if row["is_gateway"]:
        raise failed(GATEWAY)
    recipient = core.users.get(profile)                  # профиля нет — его отказ `no_profile`
    if recipient.kind == "guest":
        raise failed(HOLDER)
    owner = int(row["client_id"])
    if owner == int(profile):
        # устройство и так его — и когда оно у держателя: забрать у держателя переводом нельзя
        raise failed(OWN_DEVICE)
    donor = _profile(core, owner)
    holder = None if row["holder_client_id"] is None else int(row["holder_client_id"])
    show_new = core.relocation.get().state().show_new
    # имена сторон — какими они были до перевода
    to_person = core.say.person(profile)
    donor_person = None if donor is None or donor.service else core.say.person(owner)
    gone = holder if holder is not None and holder != profile else None
    holder_person = None if gone is None else core.say.person(gone)
    backup: list[Keys] = []
    if gone is not None:
        # строка прочитана до имён сторон, а предъявление кода и переход к держателю идут без замка: решать
        # о местах и перевыпуске ключей по устаревшей строке — отказать «нет мест» тому, чей ответ «уже
        # его» или «устарело», а без предела — перевыпустить ключи, чтобы тут же вернуть их
        _same(core.must(device), row, profile)
        limit = 0 if recipient.service else int(recipient.device_limit)
        if limit != 0 and not add_slot and core.store.count(profile, show_new) >= limit:
            raise failed(NO_SEAT)
        if not row["private_key"]:
            raise failed(NO_KEY)
        backup = rekey_pair(core, row)
    try:
        with core.store.tx(immediate=True):
            rows = core.pair(core.must(device))
            _same(rows[0], row, profile)
            _served(core, rows)
            # предел — под замком: правка предела между показом кнопки и переводом иначе затиралась
            # бы прочитанным раньше значением
            fresh = _profile(core, profile)
            limit = 0 if recipient.service else int((fresh or recipient).device_limit)
            # «без предела» не трогается: протухшая кнопка «добавить место» не должна превращать его
            # в предел из одного места
            bumped = add_slot and limit != 0
            if bumped:
                limit = int(core.users.limit_raise(profile, limit + 1, notify=False))
            elif limit != 0 and core.store.count(profile, show_new) >= limit:
                raise failed(NO_SEAT)                    # иначе «3 из 2»
            for rec in rows:
                core.store.put(int(rec["id"]), {"client_id": profile, "holder_client_id": None})
                # невостребованный код передачи выдал прежний владелец: новому он не нужен
                core.identity.code_drop("holder", int(rec["id"]))
            for rec in rows:
                for one in core.lifecycle.get():
                    one.device_moved(int(rec["id"]), owner, "moved")
            core.access.changed(None)
            seat = core.seat(profile, limit, show_new)
            donor_seat = None if donor is None or donor.service else \
                core.seat(owner, int(donor.device_limit), show_new)
            core.say.moved(ref(int(row["id"]), str(row["name"])), to_person, seat, bumped, donor_person, donor_seat,
                           holder_person)
    except BaseException:
        if backup:
            restore(core, backup)
        raise
    return Moved(device=core.get(device), donor=donor_seat, recipient=seat, slot_added=bumped,
                 rekeyed=bool(backup), holder=gone)


def rehome(core: Core, device: DeviceId, profile: ProfileId) -> None:
    """Держатель стал владельцем: пиры в ядре те же, места не считаются («3 из 2» честно)."""
    with core.store.tx(immediate=True):
        row = core.store.get(device)
        if row is None:
            return
        owner = int(row["client_id"])
        rows = core.pair(row)
        for rec in rows:
            core.store.put(int(rec["id"]), {"client_id": profile, "holder_client_id": None})
        for rec in rows:
            for one in core.lifecycle.get():
                one.device_moved(int(rec["id"]), owner, "rehomed")


__all__ = ["move", "rehome"]
