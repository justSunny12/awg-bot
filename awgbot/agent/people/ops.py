"""ops.py — исполнитель договора модуля people: сценарии нескольких модулей области людей.

Своих данных, своей стороны хоста и своих кодов отказа нет: сценарий отдаёт отказ шага как есть.
Публичных методов вне `Api` нет; исполнение порта `identity.Completes` (`serves.py`) зовёт закрытое
`_invite_claimed`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.blocks.model import Blocked, ManualProfile, ManualProfiles
from awgbot.agent.devices.model import Device
from awgbot.agent.devices.model import Name as DeviceName
from awgbot.agent.identity.model import Claimed
from awgbot.agent.people import _block, _bootstrap, _claim, _device, _profile, _recipients
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.people.model import Bootstrap, PauseDays, Recipient, Removed
from awgbot.agent.subscription.model import Kind
from awgbot.agent.users.model import DeviceLimit, Name, Profile, ProfileSet
from awgbot.proto.types import Bytes


class People:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def create(self, name: Name, device_limit: DeviceLimit, kind: Kind | None = None,
               traffic_limit: Bytes = Bytes(0)) -> Profile:
        return _profile.create(self._ctx, name, device_limit, kind, traffic_limit)

    def remove(self, profile: ProfileId) -> Removed:
        return _profile.remove(self._ctx, profile)

    def block(self, profile: ProfileId, reason: ManualProfile, pause: PauseDays | None = None) -> Blocked:
        return _block.block(self._ctx, profile, reason, pause)

    def unblock(self, profile: ProfileId, reasons: ManualProfiles) -> Blocked:
        return _block.unblock(self._ctx, profile, reasons)

    def device_limited(self, profile: ProfileId, name: DeviceName, limit: Bytes = Bytes(0)) -> Device:
        return _device.device_limited(self._ctx, profile, name, limit)

    def admin_bootstrap(self) -> Bootstrap:
        return _bootstrap.bootstrap(self._ctx)

    def recipients(self, profiles: ProfileSet, owners_only: bool = False) -> list[Recipient]:
        return _recipients.recipients(self._ctx, profiles, owners_only)

    # ── закрытое: исполнение порта нижнего ───────────────────────────────────
    def _invite_claimed(self, claimed: Claimed) -> None:
        _claim.complete(self._ctx, claimed)


__all__ = ["People"]
