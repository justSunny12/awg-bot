"""_move.py — перевод устройства другому владельцу и переход к держателю, ставшему владельцем.

Перевод — парно: перенеси одну запись, и пара разорвётся между профилями. Держатель снимается всегда:
держать можно устройства только одного владельца. Было у держателя, и он не новый владелец, — ключи
перевыпускаются до перевода (вне его транзакции: хост ею не откатывается), не вышел перевод —
возвращаются прежние. Перевод, место и строки соседей по новому владельцу (`Lifecycle.device_moved`:
причины от прежнего уходят, нового — ложатся) — одна транзакция.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices._rekey import Keys, rekey_pair, restore
from awgbot.agent.devices._say import ref
from awgbot.agent.devices.model import GATEWAY, HOLDER, NO_KEY, NO_SEAT, Moved
from awgbot.agent.users.model import Profile
from awgbot.proto.errors import ApiError


def _profile(core: Core, owner: ProfileId) -> Profile | None:
    try:
        return core.users.get(owner)
    except ApiError as e:
        if e.name != "failed":
            raise
        return None


def move(core: Core, device: DeviceId, profile: ProfileId, add_slot: bool) -> Moved:
    row = core.must(device)
    if row["is_gateway"]:
        raise failed(GATEWAY)
    recipient = core.users.get(profile)                  # профиля нет — его отказ `no_profile`
    if recipient.kind == "guest":
        raise failed(HOLDER)
    owner = int(row["client_id"])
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
        limit = 0 if recipient.service else int(recipient.device_limit)
        if limit != 0 and not add_slot and core.store.count(profile, show_new) >= limit:
            raise failed(NO_SEAT)
        if not row["private_key"]:
            raise failed(NO_KEY)
        backup = rekey_pair(core, row)
    try:
        with core.store.tx(immediate=True):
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
            rows = core.pair(core.must(device))
            for rec in rows:
                cols: dict[str, object] = {"client_id": profile}
                if holder is not None:
                    cols["holder_client_id"] = None
                core.store.put(int(rec["id"]), cols)
                if holder is not None:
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
