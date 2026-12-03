"""model.py — типы договора модуля blocks. Причины — словами; как они лежат в базе (биты в таблицах
`block_profile`, `block_device` — закрытый `blocks/_bits.py`), договор не говорит. Слова для человека
по причинам — `render` и `bot/texts` по коду."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.proto.types import Max

# порядок перечня — порядок, в котором причины отдаются в ответах
Reason = Literal["expiry", "traffic_device", "traffic_profile", "admin_silent", "admin_notified", "user", "paused"]
ManualDevice = Literal["admin_silent", "admin_notified", "user"]
ManualProfile = Literal["admin_silent", "admin_notified"]
ManualDevices = Annotated[list[ManualDevice], Max(3)]
ManualProfiles = Annotated[list[ManualProfile], Max(2)]

HIDDEN: Final[frozenset[Reason]] = frozenset({"admin_silent"})   # всегда скрыта от пользователя и держателя
# следствия подписки и предела профиля: на устройстве они всегда от владельца
FROM_OWNER: Final[frozenset[Reason]] = frozenset({"expiry", "traffic_profile", "paused"})


@dataclass(frozen=True)
class Closure:
    """Причины на цели. `reasons` — причины, видимые тому, кто спрашивает: администратору и вызову без
    актора — все, пользователю и держателю — без скрытых от них. `shown` — причины, видимые владельцу и
    держателю цели, кто бы ни спрашивал (не-администратору совпадает с `reasons`): без `admin_silent`
    всегда; без `paused` — когда идёт приостановка администратора, а из ручных причин на профиле-владельце
    стоит только `admin_silent`."""
    reasons: list[Reason]
    shown: list[Reason]


@dataclass(frozen=True)
class DeviceClosure:
    """Причины на устройстве владельца — поля как у `Closure`."""
    device: DeviceId
    reasons: list[Reason]
    shown: list[Reason]


@dataclass(frozen=True)
class ProfileClosure:
    """Причины на профиле — поля как у `Closure`."""
    profile: ProfileId
    reasons: list[Reason]
    shown: list[Reason]


@dataclass(frozen=True)
class Blocked:
    """Исход ручной блокировки или её снятия: причины после операции, видимые действующему, и менялись ли
    они."""
    reasons: list[Reason]
    changed: bool


Failed = Literal["no_profile", "no_device", "gateway", "admin_profile"]
NO_PROFILE: Final = "no_profile"
NO_DEVICE: Final = "no_device"
GATEWAY: Final = "gateway"                                   # устройство в слоте шлюза не блокируется
ADMIN_PROFILE: Final = "admin_profile"                       # профиль администратора и служебный не блокируются
# `denied{why}`
Denied = Literal["reason"]
REASON: Final = "reason"                                     # эту причину ставит и снимает только администратор

__all__ = ["ADMIN_PROFILE", "Blocked", "Closure", "Denied", "DeviceClosure", "FROM_OWNER", "Failed", "GATEWAY",
           "HIDDEN", "ManualDevice", "ManualDevices", "ManualProfile", "ManualProfiles", "NO_DEVICE", "NO_PROFILE",
           "ProfileClosure", "REASON", "Reason"]
