"""api.py — договор модуля access: кто действует и что ему можно.

Клиент только опознаёт: называет актора и рисует экран по ответу `whoami`.
Что актору можно, решает агент — политикой (`policy.py`), одной записью на
операцию. Проверок две, и обе зовёт диспетчер (`Guard`): по роли — до разбора
аргументов (кому операция закрыта, тот не узнаёт, годятся ли его аргументы),
по цели — после («свой профиль», «своё или переданное устройство»).

Кто чем владеет, модуль сам не знает: профили и устройства — у своих модулей,
их ответы приходят портами от сборки (`Owners`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Mapping, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId, Who
from awgbot.proto.ops import read

if TYPE_CHECKING:
    from awgbot.proto.dispatch import Op, Session       # диспетчер тянет транспорт — договору нужны только имена типов


class Owners(Protocol):
    """Что модулям профилей и устройств известно о владении — порт от сборки."""

    def profile_of(self, participant: int) -> tuple[ProfileId | None, ProfileId | None, str]:
        """Профили участника: (свой, профиль-держатель, имя для подписи); нет — `None` и пустая
        строка. Профиль у участника один: обычный — свой, и он же держатель, если ему передавали
        устройства; профиль, заведённый под переданное устройство, — только держатель."""

    def held(self, holder: ProfileId) -> list[DeviceId]:
        """Устройства, переданные профилю-держателю."""

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        """(профиль-владелец, профиль-держатель) устройства; устройства нет — (`None`, `None`)."""


class Api(Protocol):
    @read
    def whoami(self) -> Who:
        """Кто действует в этом вызове: участник актора, его роли, свой профиль,
        переданные ему устройства. Актор без участника — посторонний: ответ без
        ролей и профиля, не отказ (клиент покажет ему, как предъявить код)."""


class Guard(Protocol):
    """Проверки прав для диспетчера и цель операции для журнала действий."""

    def authorize(self, session: "Session", actor: str | None, op: "Op") -> None:
        """Право актора на операцию по роли и поставщику — до разбора
        аргументов. Нет записи политики — `denied{why: no_rule}`; операция для
        своих или нет нужной роли — `denied{why: role}`; не тот поставщик —
        `denied{why: via}`. Актора нет вовсе — `denied{why: role}`."""

    def authorize_args(self, session: "Session", actor: str | None, op: "Op", kwargs: Mapping[str, object]) -> None:
        """Право на цель — после разбора аргументов: правило владения записи
        политики. `admin` и `peer_admin` проходят всегда; `user` — свой профиль
        и свои устройства; `holder` — переданные ему устройства. Цель чужая или
        её нет — одно `denied{why: owner}`: по ответу не узнать, существует ли
        чужой профиль или устройство."""

    def target_of(self, op: str, kwargs: Mapping[str, object]) -> str:
        """Цель операции для журнала действий — `profile:12`, `device:40`;
        у операции без цели — пустая строка."""
