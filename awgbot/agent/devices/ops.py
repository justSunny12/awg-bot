"""ops.py — исполнение договора модуля devices: устройства, выдача адреса, передача, пара переезда.

Чтения одного ответа — под снимком. Действия, которые трогают хост, — по частям (`_add`, `_remove`,
`_rekey`, `_move`, `_twin`): запись транзакцией ядра, пир — портом `Peering` в порядке, названном в
договоре. Передача кодом и уход держателя — `_handover`; первое устройство администратора и пир
карантина — `_add`. О снятом, переведённом и переданном устройстве людям модуль говорит сам (`_say`).
"""
from __future__ import annotations

import builtins  # в классе `Api` имя `list` занято операцией: встроенный тип — `builtins.list`
from typing import Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices import _add, _handover, _move, _rekey, _remove, _twin
from awgbot.agent.devices._core import Core, Pairs, View, failed
from awgbot.agent.devices.model import (NO_DEVICE, Addresses, Device, Held, Lent, Moved, Name, Named, Owners,
                                        PageLimit, Parties, Party, Removed, Seat, Secret, Target, Wire)
from awgbot.agent.devices.store import Row
from awgbot.agent.identity.model import BindingRef, Issued
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Page, WgKey, WgPriv

_PAGE: Final = 200                                       # профилей за проход по списку администратора


class Devices:
    def __init__(self, core: Core) -> None:
        self._core: Final = core

    # ── общее чтений ─────────────────────────────────────────────────────────
    def _devices(self, rows: builtins.list[Row], view: View, pairs: Pairs | None = None) -> builtins.list[Device]:
        # коды передачи и вторые записи пар — одним чтением на ответ, а не запросом на запись
        if not rows:
            return []
        handovers = self._core.handovers()
        pairs = self._core.pairs(rows) if pairs is None else pairs
        return [self._core.device(r, view, pairs, handovers) for r in rows]

    def _party(self, profile: ProfileId) -> Party:
        """Сторона — профилем и привязками его участника; участника нет (приглашение не предъявлено,
        служебный профиль) или его уже не найти — без привязок."""
        prof = self._core.users.get(profile)
        bindings: builtins.list[BindingRef] = []
        if prof.participant is not None:
            try:
                found = self._core.identity.get(prof.participant).bindings
            except ApiError as e:
                if e.name != "failed":
                    raise
                found = []
            bindings = [BindingRef(provider=b.provider, subject=b.subject, label=b.label, handle=b.handle)
                        for b in found]
        return Party(profile=profile, name=prof.name, bindings=bindings)

    def _side(self, seen: dict[int, Party], profile: int) -> Party:
        """Сторона ответа из многих записей — раз на разный профиль, а не на запись: у держателя все переданные
        устройства часто одного владельца, и профиль с привязками читался бы на каждое."""
        if profile not in seen:
            seen[profile] = self._party(profile)
        return seen[profile]

    # ── чтение ───────────────────────────────────────────────────────────────
    def get(self, device: DeviceId) -> Device:
        return self._core.get(device)

    def list(self, profile: ProfileId, after: int = 0, limit: PageLimit = 50) -> Page[Device]:
        size = max(1, int(limit))
        core = self._core
        with core.store.snapshot():
            view = core.view()
            rows = core.store.page(profile, view.relocating.show_new, max(0, int(after)), size + 1)
            items = tuple(self._devices(rows[:size], view))
        return Page(items=items, next=items[-1].id if len(rows) > size and items else None)

    def of_profile(self, profile: ProfileId) -> builtins.list[Device]:
        core = self._core
        with core.store.snapshot():
            view = core.view()
            return self._devices(core.store.of_owner(profile, view.relocating.show_new), view)

    def all(self) -> builtins.list[Device]:
        core = self._core
        with core.store.snapshot():
            rows = core.store.all()
            return self._devices(rows, core.view(), Pairs(rows))

    def held(self, holder: ProfileId) -> builtins.list[Held]:
        core = self._core
        with core.store.snapshot():
            view = core.view()
            rows = core.store.held(holder, view.relocating.show_new)
            handovers = core.handovers() if rows else frozenset()
            pairs = core.pairs(rows)
            seen: dict[int, Party] = {}
            return [Held(device=core.device(r, view, pairs, handovers), owner=self._side(seen, int(r["client_id"])))
                    for r in rows]

    def lent(self, profile: ProfileId) -> builtins.list[Lent]:
        core = self._core
        with core.store.snapshot():
            view = core.view()
            rows = core.store.lent(profile, view.relocating.show_new)
            handovers = core.handovers() if rows else frozenset()
            pairs = core.pairs(rows)
            seen: dict[int, Party] = {}
            return [Lent(device=core.device(r, view, pairs, handovers),
                         holder=self._side(seen, int(r["holder_client_id"]))) for r in rows]

    def seats(self, profile: ProfileId) -> Seat:
        with self._core.store.snapshot():
            return self._core.seats(profile)

    def unassigned(self) -> builtins.list[Device]:
        core = self._core
        with core.store.snapshot():
            view = core.view()
            return self._devices(core.store.of_owner(view.service, view.relocating.show_new), view)

    def unassigned_count(self) -> int:
        core = self._core
        with core.store.snapshot():
            return core.store.count(core.users.service(), core.relocation.get().state().show_new)

    def owners(self, device: DeviceId) -> Owners:
        row = self._core.store.get(device)
        if row is None:
            return Owners(owner=None, holder=None)
        holder = row["holder_client_id"]
        return Owners(owner=int(row["client_id"]), holder=None if holder is None else int(holder))

    def parties(self, device: DeviceId) -> Parties:
        with self._core.store.snapshot():
            row = self._core.must(device)
            holder = row["holder_client_id"]
            return Parties(device=int(row["id"]), owner=self._party(int(row["client_id"])),
                           holder=None if holder is None else self._party(int(holder)))

    def move_targets(self, device: DeviceId) -> builtins.list[Target]:
        core = self._core
        with core.store.snapshot():
            current = int(core.must(device)["client_id"])
            show_new = core.relocation.get().state().show_new
            out: builtins.list[Target] = []
            after = 0
            while True:
                page = core.users.list(order="name", after=after, limit=_PAGE)
                for prof in page.items:
                    if prof.kind != "owner" or prof.service or prof.id == current:
                        continue
                    limit = int(prof.device_limit)
                    out.append(Target(profile=prof.id, name=prof.name,
                                      free=limit == 0 or core.store.count(prof.id, show_new) < limit))
                if page.next is None:
                    return out
                after = page.next

    def wire(self) -> builtins.list[Wire]:
        # строки одного запроса и ничего на запись: сверке и опросу трафика нужны ключ, адрес, интерфейс и
        # ссылка пары — без кода передачи, окна переезда и служебного профиля
        core = self._core
        with core.store.snapshot():
            rows = core.store.all()
            lanes = tuple(core.peering.get().lanes())
        ids = {int(r["id"]) for r in rows}
        out: builtins.list[Wire] = []
        for row in rows:
            holder, first = row["holder_client_id"], row["twin_of"]
            out.append(Wire(device=int(row["id"]), profile=int(row["client_id"]),
                            holder=None if holder is None else int(holder), name=str(row["name"]),
                            public_key=WgKey(str(row["public_key"])), address=Addr4(str(row["address"])),
                            iface=core.iface(row["iface"], lanes), gateway=bool(row["is_gateway"]),
                            # висячая ссылка (первой записи уже нет) — «пары нет», как у `Core.device`
                            twin_of=int(first) if first is not None and int(first) in ids else None,
                            main=not str(row["iface"] or "")))
        return out

    def pair(self, device: DeviceId) -> builtins.list[Device]:
        core = self._core
        with core.store.snapshot():
            row = core.store.get(device)
            if row is None:
                return []
            view = core.view()
            return [core.device(r, view) for r in core.pair(row)]

    def secret(self, device: DeviceId) -> Secret:
        core = self._core
        with core.store.snapshot():
            row = core.must(device)
            lanes = tuple(core.peering.get().lanes())
        private = row["private_key"]
        return Secret(device=int(row["id"]), private_key=WgPriv(str(private)) if private else None,
                      public_key=WgKey(str(row["public_key"])), preshared_key=WgPriv(str(row["preshared_key"])),
                      address=Addr4(str(row["address"])), iface=core.iface(row["iface"], lanes),
                      profile=int(row["client_id"]), gateway=bool(row["is_gateway"]),
                      holder=None if row["holder_client_id"] is None else int(row["holder_client_id"]))

    def by_pubkey(self, public_key: WgKey) -> Device | None:
        core = self._core
        with core.store.snapshot():
            row = core.store.by_pubkey(str(public_key))
            return None if row is None else core.device(row, core.view())

    def admin_addresses(self) -> builtins.list[Addr4]:
        core = self._core
        with core.store.snapshot():
            admin = core.users.admin()
            if admin is None:
                return []
            # переданное держателю — уже не устройство администратора
            return [Addr4(str(r["address"])) for r in core.store.owner_records(admin.id)
                    if r["holder_client_id"] is None]

    def names(self, addresses: Addresses) -> builtins.list[Named]:
        core = self._core
        wanted = list(dict.fromkeys(str(a) for a in addresses))
        with core.store.snapshot():
            live = {a: core.store.by_address(a) for a in wanted}
            archived = core.store.archived_names([a for a, row in live.items() if row is None])
        out: builtins.list[Named] = []
        for address in wanted:
            row = live[address]
            if row is not None:
                out.append(Named(address=Addr4(address), name=str(row["name"]), archived=False))
            elif address in archived:
                out.append(Named(address=Addr4(address), name=archived[address], archived=True))
        return out

    # ── действия ─────────────────────────────────────────────────────────────
    def add(self, profile: ProfileId, name: Name, add_slot: bool = False) -> Device:
        return _add.add(self._core, profile, str(name), add_slot)

    def remove(self, device: DeviceId) -> Removed:
        return _remove.remove(self._core, device)

    def remove_with_profile(self, device: DeviceId) -> Removed | None:
        return _remove.remove_with_profile(self._core, device)

    def discard(self, device: DeviceId) -> bool:
        return _remove.discard(self._core, device)

    def forget(self, device: DeviceId) -> Removed | None:
        return _remove.forget(self._core, device)

    def rename(self, device: DeviceId, name: Name) -> Device:
        core = self._core
        with core.store.tx(immediate=True):
            for rec in core.pair(core.must(device)):
                core.store.put(int(rec["id"]), {"name": str(name)})
        return core.get(device)

    def rekey(self, device: DeviceId) -> Device:
        return _rekey.rekey(self._core, device)

    def move(self, device: DeviceId, profile: ProfileId, add_slot: bool = False) -> Moved:
        return _move.move(self._core, device, profile, add_slot)

    def handover(self, device: DeviceId) -> Issued:
        return _handover.handover(self._core, device)

    def handover_regenerate(self, device: DeviceId) -> Issued:
        return _handover.regenerate(self._core, device)

    # ── для модулей агента ───────────────────────────────────────────────────
    def rehome(self, device: DeviceId, profile: ProfileId) -> None:
        _move.rehome(self._core, device, profile)

    def quarantine(self, public_key: WgKey, preshared_key: WgPriv, address: Addr4, iface: IfName) -> DeviceId | None:
        return _add.quarantine(self._core, public_key, preshared_key, address, iface)

    def gateway_put(self, device: DeviceId, on: bool) -> None:
        core = self._core
        with core.store.tx(immediate=True):
            row = core.store.get(device)
            if row is None:
                raise failed(NO_DEVICE)
            for rec in core.pair(row):
                if bool(rec["is_gateway"]) != on:
                    core.store.put(int(rec["id"]), {"is_gateway": 1 if on else 0})

    def admin_device(self, again: bool) -> Device:
        return _add.admin_device(self._core, again)

    def twin_add(self, device: DeviceId, iface: IfName) -> DeviceId:
        return _twin.twin_add(self._core, device, iface)

    def twin_drop(self, device: DeviceId) -> bool:
        return _twin.twin_drop(self._core, device)

    def twin_keep(self, device: DeviceId) -> bool:
        return _twin.twin_keep(self._core, device)

    def iface_promoted(self, old: IfName, new: IfName) -> int:
        return _twin.iface_promoted(self._core, old, new)


__all__ = ["Devices"]
