"""model.py — типы договора модуля access.

Роли. Хранятся только роли без профиля (`admin`, `peer_admin` — у участника);
`user` и `holder` выводятся: участник со своим профилем — пользователь,
участник с профилем-держателем — держатель переданных ему устройств.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.proto.types import Actor, Max, Min

RoleName = Literal["admin", "peer_admin", "user", "holder"]
ProfileId = Annotated[int, Min(1)]
DeviceId = Annotated[int, Min(1)]
Name = Annotated[str, Max(128)]

# Чья цель: `none` — операции цель не нужна (хватает роли); `profile` — профиль, названный
# аргументом, свой; `self` — профиль, названный аргументом, свой или свой профиль-держатель (чтения,
# без которых держатель не нарисует свой экран: профиль, срок, расход); `device` — устройство,
# названное аргументом, своё или переданное; `owned` — устройство своего профиля: держателю
# переданного так нельзя (удалить, передать дальше).
Owning = Literal["none", "profile", "self", "device", "owned"]
# Через кого действует актор: пусто — через любого поставщика
Via = Literal["telegram", "cli", "apikey"]


@dataclass(frozen=True)
class Who:
    """Кто действует в этом вызове — всё, что клиенту нужно, чтобы нарисовать
    свой экран. Актора без участника (посторонний) агент тоже называет: ролей
    у него нет, профиля нет."""
    actor: Actor
    participant: Annotated[int, Min(1)] | None
    roles: list[RoleName]
    profile: ProfileId | None            # свой профиль (не профиль-держатель)
    holder: ProfileId | None             # профиль-держатель, если участнику передавали устройства
    held: list[DeviceId]                 # переданные ему устройства
    name: Name                           # как его назвать: имя профиля, иначе подпись участника


# причины отказа `denied{why}`
NO_RULE: Final = "no_rule"               # операции нет в политике: закрыта, пока её не назвали
ROLE: Final = "role"                     # у актора нет нужной роли
VIA: Final = "via"                       # операция доступна через другого поставщика
OWNER: Final = "owner"                   # цель чужая
FENCED: Final = "fenced"                 # сервер лишён кворума: действие вне перечня политики не исполняется
WORDS: Final[Mapping[str, str]] = {
    NO_RULE: "операция закрыта",
    ROLE: "недостаточно прав",
    VIA: "так эту операцию не вызвать",
    OWNER: "это не ваше",
    FENCED: "сервер без кворума",
}
# у `unavailable` проверки прав: ограждён ли сервер, узнать не удалось — действие не исполнено
FENCE_UNREAD: Final = "fence"
