"""_core.py — общее исполнителя `Api` и проверок диспетчера: таблица правил, порты, взгляд на актора.

Роли актора собираются из двух мест: хранимые (`admin`, `peer_admin`) — у участника его привязки
(порт `Actors`), выведенные (`user`, `holder`) — из того, какие профили у участника есть (порт
`Owners`). Всё это читается одним снимком на проверку: роль по участнику одного мгновения и
профиль по участнику другого дали бы права, которых не было ни в одно мгновение.

Актор цикла интерфейса (`adapter:<имя>`) участника не имеет: роль `adapter` даёт сам префикс, и
человеку она не достаётся никогда — у привязки человека такого поставщика нет.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Callable, Final, Mapping

from awgbot.agent.access.api import Actors, Fence, Owners
from awgbot.agent.access.model import HeldRef, ParticipantId, ProfileId, RoleName, Rule, Via
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import Bind
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Actor

ADAPTER: Final = "adapter"
# порядок ролей в ответе `whoami` — от широких прав к узким
ROLE_ORDER: Final[tuple[RoleName, ...]] = ("admin", "peer_admin", "user", "holder", "adapter")
_VIAS: Final[Mapping[str, Via]] = {"telegram": "telegram", "cli": "cli"}


@dataclass(frozen=True)
class Seen:
    """Актор глазами одного снимка: участник, его роли и профили."""
    participant: ParticipantId | None
    roles: frozenset[RoleName]
    profile: ProfileId | None
    holder: ProfileId | None
    held: tuple[HeldRef, ...]
    name: str


NOBODY: Final = Seen(None, frozenset(), None, None, (), "")
_ADAPTER: Final = Seen(None, frozenset({"adapter"}), None, None, (), "")


def denied(why: str) -> ApiError:
    return ApiError("denied", {"why": why})


def via_of(actor: str) -> str:
    """Через кого пришёл актор: поставщик его привязки; у цикла интерфейса — канал, которым он
    служит (`adapter:telegram` действует через `telegram`)."""
    provider, _, subject = actor.partition(":")
    return subject if provider == ADAPTER else provider


@dataclass(frozen=True)
class Core:
    """`rules` — таблица правил роли; `snapshot` — читающая транзакция ядра; `events` — выпуск
    сигнала; места портов берутся при обращении (сборка ставит их после того, как собраны
    верхние)."""
    rules: Mapping[str, Rule]
    actors: Bind[Actors]
    owners: Bind[Owners]
    fence: Bind[Fence]
    snapshot: Callable[[], AbstractContextManager[None]]
    events: Emitter
    actor: Callable[[], str | None]

    def look(self, actor: str | None) -> Seen:
        """Участник актора и всё, что из него следует; зовётся под снимком. Прочие акторы
        (`open:*`, `guest:*`, `system:*`, не актор вовсе) — не люди со своей привязкой: участника
        и ролей у них нет."""
        if actor is None or not SHAPES[Actor](actor):
            return NOBODY
        provider, _, subject = actor.partition(":")
        if provider == ADAPTER:
            return _ADAPTER
        via = _VIAS.get(provider)
        if via is None:
            return NOBODY
        seen = self.actors.get().of_actor(via, subject)
        if seen is None:
            return NOBODY
        owners = self.owners.get()
        own, holder, profile_name = owners.profile_of(seen.participant)
        # Обычный профиль, которому передавали устройства, — он же и профиль-держатель, пока
        # переданное у него есть; профиль, заведённый под переданное, — держатель всегда.
        held: tuple[HeldRef, ...] = ()
        if holder is not None:
            held = tuple(owners.held(holder))
        elif own is not None:
            held = tuple(owners.held(own))
            holder = own if held else None
        roles: set[RoleName] = set(seen.roles)
        if own is not None:
            roles.add("user")
        if holder is not None:
            roles.add("holder")
        return Seen(seen.participant, frozenset(roles), own, holder, held, profile_name or seen.name)


__all__ = ["ADAPTER", "Core", "NOBODY", "ROLE_ORDER", "Seen", "denied", "via_of"]
