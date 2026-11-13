"""model.py — типы договора модуля blocks.

Причин блокировки у цели бывает несколько сразу: срок подписки, трафик, ручная
блокировка. Доступ закрыт, пока есть хоть одна; снята последняя — открыт.
В базе причины лежат маской (`masks.py`), в договоре — словами.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.proto.types import Max, Min

# причина блокировки: слова и биты маски совпадают у профиля и устройства
Reason = Literal["expiry", "traffic_device", "traffic_profile", "admin_silent", "admin_notified", "user", "paused"]
BITS: Final[Mapping[Reason, int]] = {
    "expiry": 1,                 # подписка владельца истекла
    "traffic_device": 2,         # исчерпан предел трафика самого устройства
    "traffic_profile": 4,        # исчерпан предел трафика профиля (на устройствах — следом за профилем)
    "admin_silent": 8,           # вручную администратором, пользователю не видна
    "admin_notified": 16,        # вручную администратором, пользователю видна
    "user": 32,                  # устройство закрыл сам пользователь или держатель
    "paused": 64,                # подписка приостановлена (на устройствах — следом за профилем)
}
# ручные причины — их ставит и снимает человек; остальные — следствия подписки и трафика
ManualDevice = Literal["admin_silent", "admin_notified", "user"]
ManualProfile = Literal["admin_silent", "admin_notified"]
ManualProfiles = list[ManualProfile]                         # какие ручные причины профиля снять одним действием
Reasons = list[Reason]                                       # перечень причин — именем: в договорах с операцией `list`


def reasons_of(mask: int) -> list[Reason]:
    """Маска базы — словами договора, в порядке битов."""
    return [word for word, bit in BITS.items() if mask & bit]


def mask_of(reasons: Reasons) -> int:
    """Слова договора — маской базы."""
    return sum(BITS[r] for r in set(reasons))

HIDDEN: Final[frozenset[Reason]] = frozenset({"admin_silent"})   # пользователю и держателю не показываются

PauseDays = Annotated[int, Min(0), Max(3650)]                # приостановка вместе с блокировкой: 0 — без срока

By = Literal["admin", "owner", "holder"]                     # кто закрыл или открыл
Side = Literal["owner", "holder"]                            # кому сказать: владельцу профиля или держателю устройства
What = Literal["device_blocked", "device_unblocked", "profile_blocked", "profile_unblocked"]


@dataclass(frozen=True)
class Tell:
    """Кому сказать о ручной блокировке. Сам действующий в перечень не входит.
    `device` — о каком устройстве речь; у слова владельцу о блокировке всего
    профиля — `None`."""
    to: ProfileId
    side: Side
    what: What
    by: By
    device: DeviceId | None


@dataclass(frozen=True)
class Blocked:
    """Исход ручной блокировки или её снятия. `reasons` — причины на цели после
    операции, все, скрытые тоже; `changed` — менялась ли маска; `tell` — кому
    об этом сказать (пусто, если просили без уведомления или говорить не о чем:
    при снятии говорят, только когда причин не осталось вовсе)."""
    reasons: list[Reason]
    changed: bool
    tell: list[Tell]


# причины отказов `failed{why}`
NO_PROFILE: Final = "no_profile"
NO_DEVICE: Final = "no_device"
GATEWAY: Final = "gateway"                                   # устройство стоит в слоте шлюза: не блокируется
ADMIN_PROFILE: Final = "admin_profile"                       # профиль администратора и служебный не блокируются
# причина отказа `denied{why}`
REASON: Final = "reason"                                     # эту причину ставит и снимает только администратор
