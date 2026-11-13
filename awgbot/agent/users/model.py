"""model.py — типы договора модуля users.

Профиль — то, чем человек владеет на сервере: имя, места под устройства,
причины блокировки. Кто этот человек у поставщиков (Telegram, терминал, ключ
API) — у модуля идентичности: профиль знает только номер своего участника.
Срок подписки и трафик — у своих модулей.

Виды. `owner` — обычный профиль со своей подпиской. `guest` — профиль-держатель:
без подписки и своих устройств, держит устройства, переданные ему одним
владельцем. Служебный профиль (`service`) один: на нём стоят пиры, найденные в
ядре, но не заведённые сервером.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.devices.model import Removed as DeviceRemoved
from awgbot.agent.identity.model import BindingRef, Issued, ParticipantId
from awgbot.proto.types import Max, Min, Moment

Name = Annotated[str, Min(1), Max(64)]
DeviceLimit = Annotated[int, Min(0)]                     # мест под устройства; 0 — без предела
Kind = Literal["owner", "guest"]
State = Literal["pending", "active"]                     # приглашение ещё не предъявлено / предъявлено
ProfileSet = Annotated[list[ProfileId], Max(1000)]       # набор профилей одного вопроса


@dataclass(frozen=True)
class Profile:
    id: ProfileId
    name: Name
    kind: Kind
    service: bool                                        # служебный профиль
    admin: bool                                          # профиль администратора
    state: State
    participant: ParticipantId | None                    # чей он; `None` — приглашение не предъявлено, служебный
    device_limit: DeviceLimit
    blocked: list[Reason]                                # причины блокировки, все (скрытые от пользователя — тоже)
    routing: bool                                        # администратор разрешил доступ через шлюзы
    created_at: Moment


@dataclass(frozen=True)
class Created:
    """Новый профиль и его приглашение — код показывается один раз."""
    profile: Profile
    invite: Issued


@dataclass(frozen=True)
class Owned:
    """Что участнику принадлежит. Профиль у участника один: обычный — `own`,
    и он же `holder`, если профилю передавали устройства; профиль-держатель —
    только `holder`. `name` — имя профиля (нет профиля — пусто)."""
    own: ProfileId | None
    holder: ProfileId | None
    name: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Recipient:
    """Участник, до которого доходит слово по набору профилей: владелец профилей набора
    (`owns`) и (или) держатель устройства одного из них (`holds`). Привязки участника — по
    порядку появления; какую из них сделать адресом, решает показывающая сторона."""
    participant: ParticipantId
    owns: list[ProfileId]
    holds: bool
    bindings: list[BindingRef]


Recipients = list[Recipient]                             # перечень именем: в договоре с операцией `list`


@dataclass(frozen=True)
class Removed:
    """Исход удаления профиля. `kept` — устройства, которые снять не удалось:
    пока есть хоть одно, профиль остаётся (`done` — нет); `gone` — снятые."""
    done: bool
    kept: list[DeviceId]
    gone: list[DeviceRemoved]


# причины отказов `failed{why}`
NO_PROFILE: Final = "no_profile"
ACTIVE: Final = "active"                                 # приглашение уже предъявлено — новое не нужно
HAS_ACCESS: Final = "has_access"                         # у участника уже есть свой профиль
SERVICE: Final = "service"                               # со служебным профилем и профилем администратора так нельзя
