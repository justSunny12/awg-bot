"""api.py — договор модуля users: профили.

Приглашение профиля — код модуля идентичности: этот модуль решает, что код
профилю положен, и просит его выпустить; предъявляет код человек у
идентичности (`identity.claim`), а та зовёт достройщика этого модуля
(`claimed`) — профиль получает участника и становится активным.

Срок подписки и предел трафика нового профиля создание задаёт их модулями — той
же транзакцией, что и сам профиль: заведённый профиль без срока или предела, о
которых просил администратор, не остаётся.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reasons
from awgbot.agent.devices.model import Device
from awgbot.agent.identity.model import Claimed, Issued, ParticipantId
from awgbot.agent.subscription.model import Kind
from awgbot.agent.users.model import Created, DeviceLimit, Name, Owned, Profile, ProfileSet, Recipients, Removed
from awgbot.proto.eventq import To
from awgbot.proto.ops import act, read
from awgbot.proto.types import Bytes, Page


class People(Protocol):
    """Кому из людей сказать и как их назвать — порт, его отдаёт сборка модулям, которые
    говорят людям сами (профили, подписки, блокировки, трафик, устройства). Адресат события —
    участник профиля; у кого аккаунта в чате нет, тому и прежде не писали — адресата нет."""

    def ref(self, profile: ProfileId) -> dict[str, object]:
        """Поле-ссылка события на профиль — номер и имя сейчас; профиля нет — имя пусто."""

    def to(self, profile: ProfileId, role: str) -> To | None:
        """Участник профиля адресатом в роли `role` (`user`, `holder`), если у него есть
        аккаунт в чате; иначе `None`."""

    def label(self, profile: ProfileId) -> str:
        """Подпись основного аккаунта в чате участника профиля; нет её — пусто."""

    def admin(self, profile: ProfileId) -> bool:
        """Профиль администратора установки: о правке своих условий он узнаёт с экрана."""

    def device(self, device: DeviceId) -> Device | None:
        """Устройство; нет его — `None`."""


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    def get(self, profile: ProfileId) -> Profile:
        """Профиль по номеру; нет — `failed{why: no_profile}`."""

    @read
    def list(self, after: int = 0, limit: int = 50) -> Page[Profile]:
        """Профили по возрастанию номера, начиная за `after`: обычные и
        держатели; служебного в перечне нет."""

    @read
    def recipients(self, profiles: ProfileSet, owners_only: bool = False) -> Recipients:
        """Кому слово по набору профилей (объявление администратора): участники-владельцы
        этих профилей и, кроме `owners_only`, участники-держатели их устройств — каждый один
        раз, по возрастанию номера, с привязками. Служебного профиля и профиля без участника
        (приглашение не предъявлено) в ответе нет; несуществующий номер пропускается."""

    @read
    def admin(self) -> Profile | None:
        """Профиль администратора; `None` — ещё не заведён."""

    @read
    def of_participant(self, participant: ParticipantId) -> Owned:
        """Что принадлежит участнику — для проверки прав и `whoami`."""

    @read
    def service(self) -> ProfileId:
        """Служебный профиль (он есть всегда)."""

    # ── действия администратора ──────────────────────────────────────────────
    @act
    def create(self, name: Name, device_limit: DeviceLimit, kind: Kind | None = None,
               traffic_limit: Bytes = Bytes(0)) -> Created:
        """Завести профиль, ждущий приглашения, и выпустить ему код. `kind` — первый
        период подписки (модуль подписок: от «сейчас», счёт приостановки по первой
        оплате); не назван — срок, с каким профиль заводится. `traffic_limit` — предел
        трафика за месяц (модуль трафика; 0 — без предела). Всё — одной транзакцией:
        вида периода нет в настройках — `failed{why: kind, kind}`, профиля нет."""

    @act
    def invite(self, profile: ProfileId) -> Issued:
        """Выпустить приглашение заново (ссылка потеряна): прежний код гаснет.
        Приглашение уже предъявлено — `failed{why: active}`."""

    @act
    def name_put(self, profile: ProfileId, name: Name) -> Profile:
        """Переименовать профиль. Нет его — `failed{why: no_profile}`."""

    @act
    def limit_put(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool = False,
                  plain: bool = False) -> Profile:
        """Число мест под устройства; меньше занятого — можно: лишние
        устройства остаются, новые не добавить. `notify` — сказать владельцу о
        смене числа (событием, если число изменилось, у профиля есть аккаунт
        в чате и это не профиль администратора). `plain` — то же слово без кнопки
        «💳 Подписка» (место добавлено под новое устройство, а не правкой условий)."""

    @act
    def remove(self, profile: ProfileId) -> Removed:
        """Удалить профиль вместе с устройствами. Пир устройства не снялся в
        ядре — устройство и профиль остаются: доступ работал бы, а записи, по
        которой его найти, не стало бы. Удалён — его участник без ролей
        убирается у идентичности, живое приглашение гаснет. Держателю каждого
        снятого устройства — событие «администратор удалил устройство» (и при
        частичном отказе: снятое снято). Служебный профиль и профиль
        администратора — `failed{why: service}`."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    def admin_ensure(self) -> Profile:
        """Профиль администратора есть: без срока и без предела мест, активный,
        у участника с ролью `admin`. Зовётся на старте; повтор ничего не меняет."""

    @act
    def holder_ensure(self, participant: ParticipantId, name: Name) -> Profile:
        """Профиль-держатель участника: есть — он, нет — заводится с этим
        именем. У участника свой профиль — он и держит (заводить нечего)."""

    @act
    def mask_put(self, profile: ProfileId, add: Reasons, drop: Reasons) -> Reasons:
        """Изменить маску причин профиля одной записью — только модулю
        блокировок. Ответ — причины после записи; профиля нет — пусто."""

    @act
    def claimed(self, claimed: Claimed) -> None:
        """Достройщик кода `profile` — в транзакции `identity.claim`: профиль
        `claimed.target` получает участника и становится активным. У участника
        уже есть свой профиль — `failed{why: has_access}`; профиля нет —
        `failed{why: target_gone}`. Участник держал чужие устройства
        (профиль-держатель): все они переходят в новый профиль насовсем, сколько
        бы мест в нём ни было, причины прежнего владельца с них снимаются и
        ложатся причины нового, профиль-держатель закрывается."""
