"""model.py — типы договора модуля routing (роль сервера).

Доступ через шлюзы: трафик устройств к адресам из списков уходит не напрямую,
а через шлюз. Включён ли он вообще, какой слот несёт трафик, кому разрешён и
на каких устройствах включён, личные списки адресов профилей.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Max, Min, Moment

Domain = Annotated[str, Min(1), Max(253)]
Domains = list[Domain]

Standing = Literal["alive", "dead", "unknown"]           # живость запасного слота по последним замерам


@dataclass(frozen=True)
class Standby:
    slot: SlotId
    standing: Standing


@dataclass(frozen=True)
class RoutingState:
    """`provisioned` — обвязка на сервере развёрнута; `enabled` — включён
    администратором; `working` — есть чем маршрутизировать (`why` — причина,
    когда нет); `active` — слот, несущий трафик (`None` — слотов нет);
    `virtual` — трафик несут шлюзы второго сервера; `switched_at` — когда
    трафик переложен в последний раз; `standby` — остальные слоты."""
    provisioned: bool
    enabled: bool
    working: bool
    why: Annotated[str, Max(200)]
    active: SlotId | None
    virtual: bool
    switched_at: Moment | None
    standby: list[Standby]


DomainWhy = Literal["format", "ip", "duplicate", "reserved", "too_long"]


@dataclass(frozen=True)
class DomainRefused:
    entry: Annotated[str, Max(253)]
    why: DomainWhy


@dataclass(frozen=True)
class DomainsAdded:
    """Разбор пачки адресов: `added` — что взято; `refused` — что нет и почему;
    `over_limit` — сколько не влезло в потолок списка (`limit`); из взятого
    `routed_now` направлено сразу, `routed_later` — при первом запросе устройства."""
    added: Domains
    refused: list[DomainRefused]
    over_limit: Annotated[int, Min(0)]
    limit: Annotated[int, Min(0)]
    routed_now: Annotated[int, Min(0)]
    routed_later: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Tell:
    """Кому сказать о разрешении: владельцу профиля и держателям его переданных
    устройств. `devices` — сколько устройств адресата это затронуло."""
    to: ProfileId
    what: Literal["granted", "revoked"]
    profile: ProfileId
    devices: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Counts:
    """Устройства субъекта с разрешённым доступом: свои непереданные и
    удерживаемые. Доступ у профиля включён ⇔ включён хоть на одном."""
    on: Annotated[int, Min(0)]
    total: Annotated[int, Min(0)]


@dataclass(frozen=True)
class DeviceSwitch:
    device: DeviceId
    on: bool


# причины отказов `failed{why}`
NO_SLOT: Final = "no_slot"                               # такого слота нет
BUSY: Final = "busy"                                     # идёт автоматическое переключение — повторить через несколько секунд
NOT_ALLOWED: Final = "not_allowed"                       # владельцу устройства доступ не разрешён
GATEWAY: Final = "gateway"                               # устройство в слоте шлюза: ему доступ через шлюзы не включается
SCRIPT: Final = "script"                                 # скрипт обвязки отказал (`data.detail` — его ответ)
GUEST: Final = "guest"                                   # гостевой экземпляр: обвязкой и списками хоста сервера не управляет
