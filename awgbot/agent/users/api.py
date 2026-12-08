"""api.py — договор модуля users: профили.

Приглашение профиля — код модуля идентичности: этот модуль решает, что код профилю положен, и
просит его выпустить. Срок, предел трафика, устройства, причины блокировки и доступ через шлюзы —
у своих модулей; у кого есть строки по профилю, тот узнаёт о его уходе портом `Dependents` в
транзакции снятия. Модулям выше и адаптеру интерфейса — `person` (кому сказать о профиле и как его
назвать).
"""
from __future__ import annotations

import builtins  # в классе `Api` имя `list` занято операцией: встроенный тип — `builtins.list`
from typing import Final, Protocol

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, HANDS, ParticipantId, ProfileId, internal, rule
from awgbot.agent.identity.model import Issued
from awgbot.agent.users.model import (DeviceLimit, Leaving, Member, Name, Order, Owned, PageLimit, Person,
                                      Profile, ProfileSet, Title)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Page


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="self", arg="profile")
    def get(self, profile: ProfileId) -> Profile:
        """Профиль по номеру; нет — `failed{no_profile}`. Держателю — свой профиль-держатель
        (профиль владельца переданного устройства он не читает: имя владельца — `devices.held`,
        `devices.parties`). Мгновенная."""

    @read
    @rule(ADMINS)
    def list(self, order: Order = "name", after: int = 0, limit: PageLimit = 50) -> Page[Profile]:
        """Профили — обычные и держатели, служебного нет. `after` — `next` прошлой страницы
        (клиенту — непрозрачный курсор)."""

    @read
    @internal
    def members(self, profiles: ProfileSet) -> builtins.list[Member]:
        """Участники набора профилей с привязками — каждый один раз, по возрастанию номера.
        Служебный профиль, профиль без участника и несуществующий номер пропускаются. Профили
        набора — и обычные (владельцы), и держатели: кто из них кто, знает вызывающий. Читает
        `people.recipients` (владельцы и держатели их устройств) — клиентам это чтение одно."""

    @read
    @rule(ADMINS)
    def admin(self) -> Profile | None:
        """Профиль администратора; `None` — ещё не заведён."""

    @read
    @internal
    def of_participant(self, participant: ParticipantId) -> Owned:
        """Профиль участника — проверке прав (`devices/serves.py::Owners`)."""

    @read
    @rule(ADMINS)
    def service(self) -> ProfileId:
        """Служебный профиль (есть всегда)."""

    @read
    @rule(ADMINS | ADAPTERS)
    def person(self, profile: ProfileId) -> Person:
        """Кому сказать о профиле и как его назвать; профиля нет — `Person` без участника и имени
        (не отказ: о снятом профиле говорят тем, кто остался). Модулям агента; адаптеру интерфейса — адресат
        события о профиле (дальше — `identity.get`); администратору — любым входом. Мгновенная."""

    @read
    @internal
    def owners(self) -> builtins.list[Profile]:
        """Профили-владельцы без служебного в порядке `name` — тактам и чтениям соседей."""

    # ── администратор ────────────────────────────────────────────────────────
    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def invite(self, profile: ProfileId) -> Issued:
        """Код приглашения профиля, ждущего активации; прежний гаснет. Уже предъявлено —
        `failed{active}`. Первый выпуск — тоже здесь: заведение (`people.create`) кода не выпускает."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def name_put(self, profile: ProfileId, name: Name) -> Profile:
        """Переименовать; нет профиля — `failed{no_profile}`."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def limit_put(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool = True) -> Profile:
        """Число мест; меньше занятого — можно: лишние устройства остаются, новые не добавить.
        Число изменилось и `notify` — владельцу `evt_profile_terms_changed.device_limit`
        (не профилю администратора; недостижимому — некому)."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    @internal
    def create(self, name: Name, device_limit: DeviceLimit) -> Profile:
        """Профиль, ждущий приглашения, — без кода: его выпускает `invite`. Только строка профиля:
        срок и предел задаёт сценарий (`people.create`) в той же транзакции."""

    @act
    @internal
    def limit_raise(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool) -> DeviceLimit:
        """Место под уже заведённое устройство: предел профиля — `device_limit` (занятое вместе с
        новым), если он больше нынешнего; «без предела» не трогается. Ответ — предел после.
        `notify` — владельцу то же событие числа мест без кнопки «💳 Подписка» (`actions=[]`):
        место добавлено под устройство, а не правкой условий."""

    @act
    @internal
    def activate(self, profile: ProfileId, participant: ParticipantId) -> Profile:
        """Профиль получает участника и становится активным (достройка приглашения — в
        транзакции `identity.claim`, зовёт `people/serves.py::Invites`). У участника уже есть
        обычный профиль — `failed{has_access}`; профиля нет, он служебный или уже активен —
        `failed{target_gone}`. Профиль-держатель участника этой операции не мешает: его снимает
        сценарий до активации. `access.changed()`."""

    @act
    @internal
    def remove(self, profile: ProfileId, why: Leaving = "deleted", heir: ProfileId | None = None) -> bool:
        """Снять пустой профиль одной транзакцией: `Dependents.profile_leaving` всем привязанным,
        снимок в историю, строка профиля, код приглашения (`identity.code_drop`); участник без
        ролей убирается (`identity.participant_drop`), кроме `why == "upgraded"` — он активирует
        наследника. Служебный и профиль администратора — `failed{service}`. Есть устройства —
        `failed{not_empty}` (`users` устройств не читает: проверка — внешним ключом
        `devices.client_id` без каскада, отказ базы переводится в код). `False` — профиля уже нет.
        `access.changed()`."""

    @act
    @internal
    def admin_ensure(self) -> Profile:
        """Профиль администратора есть: без предела мест, активный, у участника с ролью `admin`,
        имя пустое (слово «Администратор» подставляет показ). Зовут `people.admin_bootstrap`, исполнение
        порта `identity.AdminProfile` (участник получил роль) и шаг старта `users.admin_profile`; повтор
        ничего не меняет. Нет такого участника — `failed{no_admin}`. Заведён — `access.changed()`."""

    @act
    @internal
    def holder_ensure(self, participant: ParticipantId, name: Title) -> Profile:
        """Профиль участника, которым он держит переданные устройства: есть (обычный или
        держатель) — он; нет — заводится держатель с этим именем (пусто — назовёт показ),
        активный. `access.changed()`."""


_ALL: Final = frozenset({"get", "list", "members", "admin", "of_participant", "service", "person", "owners",
                         "invite", "name_put", "limit_put", "create", "limit_raise", "activate", "remove",
                         "admin_ensure", "holder_ensure"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}

__all__ = ["Api", "SERVED"]
