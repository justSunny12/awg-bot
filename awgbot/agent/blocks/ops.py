"""ops.py — исполнение договора модуля blocks: причины блокировки и доступ адреса в ядре.

Доступ в ядре идёт за причинами: закрывается с первой, открывается только когда сняты все. Причины
пишутся одной записью с побитовой операцией — две причины из двух потоков друг друга не затирают, а
решение «открыть» принимается по записанному. Запись — в транзакции; ядро — после её коммита
(`_gate`), отказ службы хоста при записанной причине — не отказ операции: расхождение вернёт такт
сверки.

О ручной блокировке и её снятии модуль говорит людям сам (`_say`) — событиями в той же транзакции.
Кто действует, модуль узнаёт по актору вызова: от этого — кто закрыл и кому не говорить. Своё
устройство администратор закрывает как владелец.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import OWNER, DeviceId, ProfileId, Who
from awgbot.agent.blocks import _life, _sync
from awgbot.agent.blocks._bits import BITS, reasons_of
from awgbot.agent.blocks._core import Core, failed
from awgbot.agent.blocks._say import By, Lent, Scene, ref
from awgbot.agent.blocks.model import (ADMIN_PROFILE, GATEWAY, HIDDEN, REASON, Blocked, Closure, DeviceClosure,
                                       ManualDevice, ManualDevices, ManualProfile, ManualProfiles, ProfileClosure,
                                       Reason)
from awgbot.agent.devices.model import Device
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4

# ручные причины профиля в порядке снятия: скрытая первой — о её снятии не говорят, и слово о видимой
# уходит, только когда причин уже не осталось
_PROFILE_MANUAL: Final[tuple[ManualProfile, ...]] = ("admin_silent", "admin_notified")
_DEVICE_MANUAL: Final[tuple[ManualDevice, ...]] = ("admin_silent", "admin_notified", "user")


def _denied(why: str) -> ApiError:
    return ApiError("denied", {"why": why})


def _addr_key(address: str) -> tuple[int, ...]:
    return tuple(int(x) for x in address.split(".")) if address.count(".") == 3 else (1 << 9,)


class Blocks:
    def __init__(self, core: Core) -> None:
        self._core: Final = core

    # ── общее ────────────────────────────────────────────────────────────────
    def _closed(self, devices: list[Device], full: bool) -> list[DeviceClosure]:
        out: list[DeviceClosure] = []
        for d in devices:
            found = self._core.closure(self._core.store.device(d.id), d.profile, full)
            if found.reasons:
                out.append(DeviceClosure(device=d.id, reasons=found.reasons, shown=found.shown))
        return out

    def _scene(self, look: Device) -> Scene:
        say = self._core.say
        return Scene(device=ref(look.id, look.name), owner=say.person(look.profile),
                     holder=None if look.holder is None else say.person(look.holder))

    @staticmethod
    def _by(who: Who | None, look: Device, reasons: list[ManualDevice]) -> By:
        """Кто действует на устройстве. Своё устройство — владелец, даже у администратора: о блокировке
        своего устройства «администратором» ему не скажешь. Ни своё, ни переданное, и не администратор —
        цель чужая. Вызов без актора — свой процесс, как администратор."""
        if who is None:
            return "admin"
        admin = "admin" in who.roles
        if who.profile is not None and who.profile == look.profile:
            by: By = "owner"
        elif who.holder is not None and who.holder == look.holder:
            by = "holder"
        elif admin:
            by = "admin"
        else:
            raise _denied(OWNER)
        if not admin and any(r != "user" for r in reasons):
            raise _denied(REASON)
        return by

    @staticmethod
    def _skip(who: Who | None) -> frozenset[int]:
        """Тому, кто действует, о его же действии не говорят: итог он видит сам."""
        if who is None:
            return frozenset()
        return frozenset(p for p in (who.profile, who.holder) if p is not None)

    def _seen_device(self, look: Device, full: bool, mask: int | None = None) -> list[Reason]:
        """Причины записи после действия, видимые действующему: решения «говорить ли» идут по полному
        списку, а в ответ — то, что он увидел бы чтением. Видящему всё порт приостановок не нужен.
        `mask` — маска записи после действия, если вызывающий её уже прочитал."""
        if mask is None:
            mask = self._core.store.device(look.id)
        return reasons_of(mask) if full else self._core.closure(mask, look.profile, False).reasons

    def _seen_profile(self, profile: ProfileId, mask: int, full: bool) -> list[Reason]:
        return reasons_of(mask) if full else self._core.closure(mask, profile, False, mask).reasons

    # ── чтение ───────────────────────────────────────────────────────────────
    def device(self, device: DeviceId) -> Closure:
        core = self._core
        full = core.sees_all(core.who())
        with core.store.snapshot():
            look = core.must_device(device)
            return core.closure(core.store.device(look.id), look.profile, full)

    def devices(self, profile: ProfileId) -> list[DeviceClosure]:
        full = self._core.sees_all(self._core.who())
        with self._core.store.snapshot():
            return self._closed(list(self._core.devices.of_profile(profile)), full)

    def profile(self, profile: ProfileId) -> Closure:
        core = self._core
        full = core.sees_all(core.who())
        with core.store.snapshot():
            core.users.get(profile)                      # профиля нет — его отказ `no_profile`
            return core.closure(core.store.profile(profile), profile, full)

    def profiles(self) -> list[ProfileClosure]:
        full = self._core.sees_all(self._core.who())
        with self._core.store.snapshot():
            out: list[ProfileClosure] = []
            for profile, mask in self._core.store.profiles():
                found = self._core.closure(mask, profile, full, mask)    # маска владельца — эта же строка
                out.append(ProfileClosure(profile=profile, reasons=found.reasons, shown=found.shown))
            return out

    def profile_reasons(self, profile: ProfileId) -> list[Reason]:
        core = self._core
        with core.store.snapshot():
            core.users.get(profile)                      # профиля нет — его отказ `no_profile`
            return reasons_of(core.store.profile(profile))

    def device_reasons(self, device: DeviceId) -> list[Reason]:
        core = self._core
        with core.store.snapshot():
            return reasons_of(core.store.device(core.must_device(device).id))

    def profiles_with(self, reason: Reason) -> list[ProfileId]:
        bit = BITS[reason]
        with self._core.store.snapshot():
            return [profile for profile, mask in self._core.store.profiles() if mask & bit]

    def pause_shown(self, profile: ProfileId) -> bool:
        core = self._core
        with core.store.snapshot():
            core.users.get(profile)                      # профиля нет — его отказ `no_profile`
            mask = core.store.profile(profile)
            return "paused" in core.closure(mask, profile, False, mask).shown

    def closed(self) -> list[Addr4]:
        core = self._core
        with core.store.snapshot():
            masks = core.store.devices()
            # строки записей, а не карточки: нужны номер, адрес и признак слота
            found = {str(d.address) for d in core.devices.wire() if not d.gateway and masks.get(int(d.device), 0)}
        return [Addr4(a) for a in sorted(found, key=_addr_key)]

    # ── вручную ──────────────────────────────────────────────────────────────
    def device_block(self, device: DeviceId, reason: ManualDevice) -> Blocked:
        core = self._core
        look = core.must_device(device)
        if look.gateway:
            raise failed(GATEWAY)
        who = core.who()
        by = self._by(who, look, [reason])
        scene = self._scene(look)                        # имена — какими они были до действия
        with core.store.tx(immediate=True):
            changed = core.device_put(device, reason, True)
            # тихая причина — молча; уже стоявшая — тоже: о ней сказали, когда она легла
            if changed and reason not in HIDDEN:
                core.say.device(scene, by, blocked=True, by_admin=core.actor() is not None, skip=self._skip(who))
            return Blocked(reasons=self._seen_device(look, core.sees_all(who)), changed=changed)

    def device_unblock(self, device: DeviceId, reasons: ManualDevices) -> Blocked:
        core = self._core
        look = core.must_device(device)
        wanted = [r for r in _DEVICE_MANUAL if r in reasons]
        who = core.who()
        by = self._by(who, look, wanted)
        scene = self._scene(look)
        with core.store.tx(immediate=True):
            lifted = [r for r in wanted if core.device_put(device, r, False)]
            mask = core.store.device(device)
            # говорят, только если причин не осталось вовсе и среди снятых была видимая
            if not reasons_of(mask) and any(r not in HIDDEN for r in lifted):
                core.say.device(scene, by, blocked=False, by_admin=core.actor() is not None, skip=self._skip(who))
            return Blocked(reasons=self._seen_device(look, core.sees_all(who), mask), changed=bool(lifted))

    def _lent(self, profile: ProfileId) -> list[Lent]:
        """Переданные устройства профиля с держателями — до действия."""
        say = self._core.say
        return [Lent(device=ref(d.id, d.name), holder=say.person(d.holder))
                for d in self._core.devices.of_profile(profile) if d.holder is not None]

    def profile_block(self, profile: ProfileId, reason: ManualProfile) -> Blocked:
        core = self._core
        before = core.users.get(profile)
        if before.service or before.admin:
            raise failed(ADMIN_PROFILE)
        who = core.who()
        owner = core.say.person(profile)
        lent = self._lent(profile) if reason not in HIDDEN else []
        with core.store.tx(immediate=True):
            was = core.store.profile(profile)
            core.profile_put(profile, reason, True)
            for d in core.devices.of_profile(profile):
                core.device_put(d.id, reason, True)
            after = core.store.profile(profile)
            # уже стоявшая причина — молча: о ней сказали, когда она легла
            if after != was and reason not in HIDDEN:
                # профиль закрывает только администратор: держателям — «администратором» и у вызова без актора
                core.say.profile_blocked(owner, lent, skip=self._skip(who))
            return Blocked(reasons=self._seen_profile(profile, after, core.sees_all(who)), changed=after != was)

    def profile_unblock(self, profile: ProfileId, reasons: ManualProfiles) -> Blocked:
        core = self._core
        core.users.get(profile)                          # профиля нет — его отказ `no_profile`
        who = core.who()
        with core.store.tx(immediate=True):
            was = core.store.profile(profile)
            # только то, что на профиле стоит: снятие причины, которой нет, не говорит «разблокировано»
            # тем, кого не блокировали
            todo = [r for r in _PROFILE_MANUAL if r in reasons and was & BITS[r]]
            if not todo:
                return Blocked(reasons=self._seen_profile(profile, was, core.sees_all(who)), changed=False)
            owner = core.say.person(profile)
            lent = self._lent(profile)
            for reason in todo:
                core.profile_put(profile, reason, False)
                freed: list[Lent] = []
                for d in core.devices.of_profile(profile):
                    core.device_put(d.id, reason, False)
                    if d.holder is not None and not core.store.device(d.id):
                        freed.extend(x for x in lent if x.device["id"] == d.id)
                if reason not in HIDDEN:                 # о скрытой причине не знали — о её снятии не говорят
                    core.say.profile_unblocked(owner, not core.store.profile(profile), freed, skip=self._skip(who))
            after = core.store.profile(profile)
            return Blocked(reasons=self._seen_profile(profile, after, core.sees_all(who)), changed=after != was)

    # ── следствия подписки и трафика ─────────────────────────────────────────
    def device_put(self, device: DeviceId, reason: Reason, on: bool) -> bool:
        return self._core.device_put(device, reason, on)

    def profile_put(self, profile: ProfileId, reason: Reason, on: bool) -> bool:
        return self._core.profile_put(profile, reason, on)

    # ── сверки ───────────────────────────────────────────────────────────────
    def sync(self, prune: bool = False) -> int:
        return _sync.sync(self._core, prune)


__all__ = ["Blocks"]
