"""_core.py — общее частей модуля blocks: что модуль получил от сборки и причины на цели.

От сборки модуль получил и порт `needs.Pauses`: чья приостановка идёт, знает только модуль подписок, а
без этого показ причин не решить — своя пауза владельца под тихой блокировкой видна, пауза
администратора — нет.

Причина ставится и снимается на обеих записях пары переезда: закрыть одну, оставив вторую, значит
подарить доступ. Устройство в слоте шлюза причин не получает: его трафик — линк шлюза, закрыть его
значит отрезать всех за шлюзом. Ядро приводится к записанному после коммита (`_gate.Gate`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import DeviceId, ProfileId, Who
from awgbot.agent.blocks._bits import ALL, BITS, PAUSED, mask_of, reasons_of
from awgbot.agent.blocks._gate import Gate
from awgbot.agent.blocks._host import Host
from awgbot.agent.blocks._say import Say
from awgbot.agent.blocks.model import FROM_OWNER, HIDDEN, NO_DEVICE, NO_PROFILE, Closure, Reason
from awgbot.agent.blocks.store import Store
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.health import api as health_api
from awgbot.agent.blocks.needs import Pauses
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.proto.errors import ApiError

UNBLOCKED: Final = "unblocked"                           # причина архива: снята последняя причина эпизода
# ручные причины профиля: устройство получает их от владельца и на нём их не отличить от своих
MANUAL_PROFILE: Final = mask_of(("admin_silent", "admin_notified"))
# что профиль раздаёт своим устройствам: ручные причины, исчерпанный предел профиля, истёкший срок,
# приостановка
OWED: Final = MANUAL_PROFILE | mask_of(FROM_OWNER)
FOLLOW: Final = mask_of(("expiry", "paused"))            # следствия подписки: идут за новым владельцем


def failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


@dataclass(frozen=True)
class Core:
    store: Store
    clock: Clock
    users: users_api.Api
    devices: devices_api.Api
    health: health_api.Api
    access: access_api.Api
    host: Host
    gate: Gate
    say: Say
    actor: Callable[[], str | None]
    pauses: Bind[Pauses]

    # ── цели ─────────────────────────────────────────────────────────────────
    def profile_or_none(self, profile: ProfileId) -> Profile | None:
        try:
            return self.users.get(profile)
        except ApiError as e:
            if e.name != "failed" or e.data.get("why") != NO_PROFILE:
                raise
            return None

    def pair(self, device: DeviceId) -> list[Device]:
        """Запись и её пара — [сама, вторая]; записи нет — пусто."""
        return list(self.devices.pair(device))

    def must_device(self, device: DeviceId) -> Device:
        pair = self.pair(device)
        if not pair:
            raise failed(NO_DEVICE)
        return pair[0]

    def who(self) -> Who | None:
        """Кто действует; вызов без актора (свой процесс) — `None`."""
        return None if self.actor() is None else self.access.whoami()

    @staticmethod
    def sees_all(who: Who | None) -> bool:
        """Видит все причины: администратор и вызов без актора. Решается раз на операцию, а не на строку
        перечня: «кто смотрит» — чтение модуля прав."""
        return who is None or "admin" in who.roles

    def closure(self, mask: int, owner: ProfileId, full: bool, owner_mask: int | None = None) -> Closure:
        """Причины цели `mask`; `owner` — профиль-владелец (у профиля — он сам); `full` — смотрящий видит всё
        (`sees_all`), иначе `reasons` — те же, что `shown`; `owner_mask` — маска владельца, если
        вызывающий её уже прочитал (у профиля — та же `mask`): тогда она не перечитывается. Приостановку, которую
        администратор поставил вместе с тихой блокировкой, пользователь и держатель не видят: иначе она
        выдала бы молчащую блокировку. Решает маска ручных причин владельца и для устройства:
        приостановка администратора ставится только с ручной блокировкой профиля, и ручная причина
        одного устройства не должна раскрывать её на одной карточке при молчащей главной. Порт
        спрашивается последним — только когда без него не решить."""
        reasons = reasons_of(mask)
        hide = (bool(mask & PAUSED)
                and (self.store.profile(owner) if owner_mask is None else owner_mask) & MANUAL_PROFILE
                == BITS["admin_silent"]
                and self.pauses.get().by_admin(owner))
        shown = [r for r in reasons if r not in HIDDEN and not (hide and r == "paused")]
        return Closure(reasons=reasons if full else list(shown), shown=shown)

    def owed(self, profile: ProfileId) -> int:
        """Причины, которые профиль раздаёт своим устройствам; служебный — никаких, профиля нет — тоже."""
        prof = self.profile_or_none(profile)
        if prof is None or prof.service:
            return 0
        return self.store.profile(profile) & OWED

    # ── запись причин ────────────────────────────────────────────────────────
    def record(self, device: Device, add: int, drop: int) -> int:
        """Маска одной записи: поставить `add`, снять `drop`; адрес — после коммита. Ответ — маска после."""
        before = self.store.device(device.id)
        after = self.store.device_mask(device.id, add, ALL & ~drop)
        if after != before:
            self.gate.touch(device.id, device.address)
        return after

    def device_put(self, device: DeviceId, reason: Reason, on: bool) -> bool:
        pair = self.pair(device)
        if not pair or (on and pair[0].gateway):
            return False                                 # шлюз не блокируется ни одной причиной
        bit = BITS[reason]
        if bool(self.store.device(pair[0].id) & bit) == on:
            return False
        with self.store.tx():
            for one in pair:
                self.record(one, bit if on else 0, 0 if on else bit)
        return True

    def profile_put(self, profile: ProfileId, reason: Reason, on: bool) -> bool:
        if self.profile_or_none(profile) is None:
            return False
        bit = BITS[reason]
        with self.store.tx():
            before = self.store.profile(profile)
            if on:
                if not before & bit:
                    self.store.profile_mask(profile, bit, ALL)
                return not before & bit
            if not before & bit:
                return False
            after = self.store.profile_mask(profile, 0, ALL & ~bit)
            # приостановка эпизода не открывает и не закрывает: у неё своя история
            if before & ~PAUSED and not after & ~PAUSED:
                self.store.profile_archive(profile, before & ~PAUSED, self.clock.moment(), UNBLOCKED)
            return True


__all__ = ["Core", "FOLLOW", "MANUAL_PROFILE", "OWED", "UNBLOCKED", "failed"]
