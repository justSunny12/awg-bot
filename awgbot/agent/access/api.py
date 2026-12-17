"""api.py — договор модуля access: кто действует и что ему можно.

Клиент только опознаёт: называет актора и рисует экран по ответу `whoami`. Что актору можно,
решает агент — по правилу операции, объявленному в договоре её модуля (`model.rule`). Проверок
две, обе зовёт диспетчер (`Guard`): по роли и поставщику — до разбора аргументов; по цели —
после.

Модуль не импортирует соседей: что ему нужно знать о людях, приходит портами от сборки (`Actors`,
`Owners`). Роли без порта, которого в роли нет, — исполнения «соседа нет» у этого модуля
(`access/serves.py`: `NoOwners` — шлюз, профилей и устройств нет).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Mapping, Protocol

from awgbot.agent.access.model import (Rule, Who,
                                       internal, rule)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Actor

if TYPE_CHECKING:
    from awgbot.proto.dispatch import Op, Session       # диспетчер тянет транспорт — договору нужны только имена типов


class Api(Protocol):
    @read
    @rule(anyone=True)
    def whoami(self) -> Who:
        """Кто действует в этом вызове: участник актора, роли, свой профиль, профиль-держатель,
        переданные ему устройства с владельцами, состояние активации. Обычный профиль, которому
        передавали устройства, — он же и `holder` (роль `holder` есть, пока `held` не пуст).
        Профиль, заведённый под переданное устройство, — держатель всегда, и когда переданного у
        него уже нет: роль `holder`, `held` пуст, состояние `invited` (профиль у участника есть,
        своего — нет).
        Актор цикла интерфейса (`adapter:<имя>`) — роль `adapter`, без участника и профиля. Актор без
        участника — ответ без ролей и профиля, не отказ. Вызов без актора или с чужим актором — отказ
        провода `denied{why: actor}`.
        Класс времени: мгновенная. Одним снимком базы: участник, роли и профили — одного мгновения."""

    @act
    @internal
    def changed(self, actor: Actor | None = None) -> None:
        """Ответ `whoami`, который клиенты помнят, устарел: у `actor` (`None` — у любого).
        Зовёт модуль, записавший то, от чего ответ зависит (привязки и роли — `identity`; участник
        профиля — `users`; держатель устройства — `devices`), в своей транзакции. Выпускает
        сигнал каталога `sig_access_changed{actor?}` (без актора — «все»; уходит после коммита
        вызывающего, откат — не уходит) — его получают интерфейсы (память «кто я» бота). Своих
        данных модуль прав не пишет. Мгновенная."""


class Guard(Protocol):
    """Проверки прав для диспетчера и цель операции для журнала действий. Не операции провода и
    не методы исполнителя `Api`: исполнение — `access/guard.py::Guard`, его отдаёт сборке
    `access/build.py::guard(built)`; диспетчер (`agent/serve.py::dispatcher`) получает его из
    собранной роли."""

    def authorize(self, session: "Session", actor: str | None, op: "Op") -> None:
        """До разбора аргументов. Нет правила — `denied{no_rule}`; нет актора, операция для своих
        или нет роли — `denied{role}`; не тот поставщик — `denied{via}` (слышит только тот, у кого
        роль есть)."""

    def authorize_rule(self, session: "Session", actor: str | None, rule: Rule) -> None:
        """Те же проверки и те же отказы, что у `authorize`, по названному правилу, а не по правилу операции этой
        роли: так провод агента сервера сверяет запрос с адресатом (операция исполняется не здесь, у шлюза)."""

    def authorize_args(self, session: "Session", actor: str | None, op: "Op", kwargs: Mapping[str, object]) -> None:
        """После разбора аргументов — правило владения. Цель чужая, её нет или аргумент не номер —
        одно `denied{owner}`; без номера цели отказ получает и администратор. Правило `donor`
        сверяет профиль аргумента с `Who.profile`, `Who.holder` и владельцами `Who.held`."""

    def target_of(self, op: str, kwargs: Mapping[str, object]) -> str:
        """Цель для журнала действий: `profile:12`, `device:40`; нет цели — пусто."""


_ALL: Final = frozenset({"whoami", "changed"})
SERVED: Final = {"server": _ALL, "gateway": _ALL}

__all__ = ["Api", "Guard", "SERVED"]
