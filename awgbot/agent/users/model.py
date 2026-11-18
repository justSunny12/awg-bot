"""model.py — типы договора модуля users: строка профиля.

Профиль — то, чем человек владеет на сервере: имя, вид, места под устройства, чей он и его
приглашение. Кто этот человек у поставщиков — у модуля идентичности: профиль знает только номер
своего участника. Срок подписки, трафик, причины блокировки, доступ через шлюзы — у своих модулей.

Виды. `owner` — обычный профиль со своей подпиской. `guest` — профиль-держатель: без подписки и
своих устройств, держит устройства, переданные ему одним владельцем. Служебный профиль (`service`)
один: на нём стоят пиры, найденные в ядре, но не заведённые сервером.

Имя, которое заводит сам агент (профиль администратора, профиль-держатель без
подписи привязки), — пустое: слово по умолчанию подставляет показ (`render`), русских имён в данных
агента нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import ParticipantId, ProfileId
from awgbot.agent.identity.model import BindingRef, Issued, Label
from awgbot.proto.types import Max, Min, Moment

Name = Annotated[str, Min(1), Max(64)]                   # имя, которое даёт человек (ввод)
Title = Annotated[str, Max(64)]                          # имя, как лежит: пусто — назовёт показ
DeviceLimit = Annotated[int, Min(0), Max(10000)]         # мест под устройства; 0 — без предела
Kind = Literal["owner", "guest"]                         # обычный со своей подпиской / держатель переданных устройств
State = Literal["pending", "active"]                     # приглашение не предъявлено / предъявлено
Order = Literal["name", "created"]                       # `name` — список администратора: его профиль первым,
                                                         # дальше по имени без учёта регистра, затем по номеру;
                                                         # `created` — по возрастанию номера
PageLimit = Annotated[int, Min(1), Max(200)]
ProfileSet = Annotated[list[ProfileId], Max(1000)]       # набор профилей аргументом
# почему профиль уходит: архив пишет каждый, у кого есть строки по профилю
Leaving = Literal["deleted", "upgraded"]                 # удалён / держатель стал владельцем


@dataclass(frozen=True)
class Profile:
    id: ProfileId
    name: Title
    kind: Kind
    service: bool                                        # служебный: пиры ядра, которых сервер не заводил
    admin: bool                                          # профиль участника с ролью `admin`
    state: State
    participant: ParticipantId | None                    # `None` — приглашение не предъявлено, служебный
    device_limit: DeviceLimit
    created_at: Moment


@dataclass(frozen=True)
class Created:
    """Новый профиль и его приглашение — код показывается один раз."""
    profile: Profile
    invite: Issued


@dataclass(frozen=True)
class Owned:
    """Профиль участника: обычный — `own`; заведённый под переданное устройство — `guest`."""
    own: ProfileId | None
    guest: ProfileId | None
    name: Title


@dataclass(frozen=True)
class Person:
    """Кому сказать о профиле и как его назвать. `reachable` — у участника есть привязка чата."""
    profile: ProfileId
    name: Title                                          # имя профиля; профиля нет — пусто
    participant: ParticipantId | None
    label: Label                                         # подпись основной привязки чата; нет её — пусто
    reachable: bool
    admin: bool
    service: bool


@dataclass(frozen=True)
class Recipient:
    """Участник профилей набора и его привязки (по порядку появления)."""
    participant: ParticipantId
    profiles: list[ProfileId]                            # какие профили набора — его
    bindings: list[BindingRef]


Recipients = list[Recipient]

Failed = Literal["no_profile", "active", "has_access", "service", "not_empty", "no_admin", "target_gone"]
NO_PROFILE: Final = "no_profile"
ACTIVE: Final = "active"                                 # приглашение уже предъявлено
HAS_ACCESS: Final = "has_access"                         # у участника уже есть свой профиль
SERVICE: Final = "service"                               # со служебным профилем и профилем администратора так нельзя
NOT_EMPTY: Final = "not_empty"                           # у профиля есть устройства: сначала снимают их
NO_ADMIN: Final = "no_admin"                             # участника с ролью `admin` нет
TARGET_GONE: Final = "target_gone"                       # код `identity` (`activate`: профиль-цель не ждёт приглашения)

__all__ = ["ACTIVE", "Created", "DeviceLimit", "Failed", "HAS_ACCESS", "Kind", "Leaving", "NOT_EMPTY", "NO_ADMIN",
           "NO_PROFILE", "Name", "Order", "Owned", "PageLimit", "Person", "Profile", "ProfileSet", "Recipient",
           "Recipients", "SERVICE", "State", "TARGET_GONE", "Title"]
