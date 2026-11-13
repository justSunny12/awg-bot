"""ops.py — исполнение договора модуля users: профили.

Каждое действие — транзакция с замком записи с первой строки: решение («профиль
ждёт приглашения», «у участника своего профиля нет») принимается по
прочитанному и сразу записывается. Чтения одного ответа — под снимком.

Что модулю нужно от соседей, приходит портами от сборки:
- `Devices` — устройства профиля и переданные ему (модуль устройств);
- `Blocks` — причины блокировки устройства, переехавшего к другому владельцу;
- `Profiles` — строки, которые заводятся и уходят вместе со строкой профиля, но
  принадлежат не этому модулю (подписка, квота, список адресов, история):
  завести их, перенести и снять — дело их владельцев;
- `People` — кому из людей сказать о правке его условий (событием в очередь `events`);
- `Terms` — срок подписки и предел трафика нового профиля (модули подписок и трафика).

Удаление профиля и снятие устройств — не одна транзакция: устройства снимаются
в ядре (служба хоста), а замок записи на всё время обращений к ней держал бы
базу. Пока хоть одно устройство осталось, профиль не удаляется.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Protocol, Sequence

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import BITS, Reason, Reasons, mask_of, reasons_of
from awgbot.agent.devices.model import Removed as DeviceRemoved
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import NO_ADMIN, TARGET_GONE, BindingRef, Claimed, Issued, ParticipantId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.subscription.model import KIND
from awgbot.agent.subscription.model import Kind as PeriodKind
from awgbot.agent.users.api import People
from awgbot.agent.users.model import (ACTIVE, HAS_ACCESS, NO_PROFILE, SERVICE, Created, DeviceLimit, Kind, Name,
                                      Owned, Profile, ProfileSet, Recipient, Recipients, Removed, State)
from awgbot.agent.users.store import Row, Store
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, Moment, Page

# строки журнала — под прежним именем: переезд кода в модуль журнал службы не меняет
log = logging.getLogger("awgbot.services")

# имя профиля администратора, который заводится на старте: его видят в списках и карточках
ADMIN_NAME: Final = "Администратор"
DELETED: Final = "deleted"                               # причина архива: профиль удалён
UPGRADED: Final = "upgraded"                             # причина архива: держатель стал владельцем
_ALL: Final = sum(BITS.values())






def _failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


class Devices(Protocol):
    """Устройства — порт к модулю устройств, отдаёт сборка."""

    def of_profile(self, profile: ProfileId) -> list[DeviceId]:
        """Устройства владельца, по одному на устройство (в окне переезда — без двойников)."""

    def held(self, holder: ProfileId) -> list[DeviceId]:
        """Устройства, переданные профилю-держателю."""

    def remove(self, device: DeviceId) -> DeviceRemoved:
        """Снять устройство (пир, запись); не снялось — `ApiError`."""

    def rehome(self, device: DeviceId, profile: ProfileId) -> None:
        """Устройство (и его пара) — владельцу `profile`, без держателя."""


class Blocks(Protocol):
    """Причины блокировки — порт к модулю блокировок."""

    def device_follow(self, device: DeviceId) -> list[Reason]:
        """Следствия подписки на перешедшем устройстве — по его новому владельцу."""


class Profiles(Protocol):
    """Строки других модулей, которые живут и уходят вместе со строкой профиля, —
    порт от сборки."""

    def new(self, name: str, device_limit: int) -> ProfileId:
        """Профиль, ждущий приглашения, и его подписка и квота с прежними умолчаниями."""

    def guest_new(self, name: str) -> ProfileId:
        """Профиль-держатель: активный, без своей подписки и предела мест."""

    def drop(self, profile: ProfileId, reason: str) -> None:
        """Удалить профиль с архивом в историю (`reason` — причина архива); его
        участника не трогать — им распоряжается этот модуль."""

    def routing_move(self, source: ProfileId, target: ProfileId) -> None:
        """Личный список адресов профиля `source` — профилю `target`."""


class Terms(Protocol):
    """Срок и предел нового профиля — порт к модулям подписок и трафика, отдаёт сборка.
    Зовётся в транзакции создания: отказ отменяет и профиль."""

    def start(self, profile: ProfileId, kind: PeriodKind) -> None:
        """Первый период подписки от «сейчас»; вида нет в настройках — `failed{why: kind}`."""

    def limit(self, profile: ProfileId, limit: Bytes) -> None:
        """Предел трафика профиля за месяц."""


def _bindings(identity: identity_api.Api, participant: int) -> list[BindingRef]:
    """Привязки участника по порядку появления; участника уже не найти — без привязок."""
    try:
        found = identity.get(participant).bindings
    except ApiError:
        return []
    return [BindingRef(provider=b.provider, subject=b.subject, label=b.label, handle=b.handle) for b in found]


class Users:
    def __init__(self, kernel: Kernel, *, clock: Clock, identity: identity_api.Api, devices: Devices,
                 blocks: Blocks, profiles: Profiles, actor: Callable[[], str | None] = call_actor,
                 events: Emitter | None = None, people: People | None = None,
                 terms: Terms | None = None) -> None:
        """`identity` — участники и коды; `devices`, `blocks`, `profiles` — порты
        соседей (их описание — у классов портов выше). `events` и `people` — куда
        и кому говорить о правке условий; сборка без них людям не говорит. `terms` —
        срок и предел нового профиля; без него создание их не задаёт."""
        self._store: Final = Store(kernel)
        self._clock: Final = clock
        self._identity: Final = identity
        self._devices: Final = devices
        self._blocks: Final = blocks
        self._profiles: Final = profiles
        self._actor: Final = actor
        self._events: Final = events
        self._people: Final = people
        self._terms: Final = terms

    # ── строки — в типы договора ─────────────────────────────────────────────
    def _admin_id(self) -> int | None:
        admin = self._identity.admin()
        return None if admin is None else admin.id

    @staticmethod
    def _profile(row: Row, admin: int | None) -> Profile:
        kind: Kind = "guest" if row["kind"] == "guest" else "owner"
        state: State = "active" if row["activation_status"] == "active" else "pending"
        participant = None if row["participant_id"] is None else int(row["participant_id"])
        return Profile(id=int(row["id"]), name=str(row["name"]), kind=kind, service=bool(row["is_service"]),
                       admin=participant is not None and participant == admin, state=state,
                       participant=participant, device_limit=int(row["device_limit"]),
                       blocked=reasons_of(int(row["block_reason"])), routing=bool(row["routing_allowed"]),
                       created_at=Moment(str(row["created_at"])))

    def _must(self, profile: int) -> Row:
        row = self._store.get(profile)
        if row is None:
            raise _failed(NO_PROFILE)
        return row

    # ── чтение ───────────────────────────────────────────────────────────────
    def get(self, profile: ProfileId) -> Profile:
        with self._store.snapshot():
            row = self._must(profile)
            return self._profile(row, self._admin_id())

    def list(self, after: int = 0, limit: int = 50) -> Page[Profile]:
        size = max(0, limit)
        with self._store.snapshot():
            rows = self._store.page(after, size + 1)
            admin = self._admin_id()
        items = tuple(self._profile(r, admin) for r in rows[:size])
        return Page(items=items, next=items[-1].id if len(rows) > size and items else None)

    def recipients(self, profiles: ProfileSet, owners_only: bool = False) -> Recipients:
        ids = sorted({int(p) for p in profiles})
        if not ids:
            return []
        owns: dict[int, set[int]] = {}
        holds: set[int] = set()
        with self._store.snapshot():
            for row in self._store.audience(ids, owners_only):
                participant = int(row["participant"])
                owns.setdefault(participant, set())
                if row["profile"] is None:
                    holds.add(participant)
                else:
                    owns[participant].add(int(row["profile"]))
            out: Recipients = []
            for participant in sorted(owns):
                out.append(Recipient(participant=participant, owns=sorted(owns[participant]),
                                     holds=participant in holds, bindings=_bindings(self._identity, participant)))
        return out

    def admin(self) -> Profile | None:
        with self._store.snapshot():
            admin = self._admin_id()
            row = self._store.of_participant(admin) if admin is not None else None
            return None if row is None else self._profile(row, admin)

    def of_participant(self, participant: ParticipantId) -> Owned:
        with self._store.snapshot():
            row = self._store.of_participant(participant)
            if row is None:
                return Owned(own=None, holder=None, name="")
            pid, name = int(row["id"]), str(row["name"])
            if row["kind"] == "guest":
                return Owned(own=None, holder=pid, name=name)
            return Owned(own=pid, holder=pid if self._devices.held(pid) else None, name=name)

    def service(self) -> ProfileId:
        found = self._store.service()
        if found is None:
            raise RuntimeError("служебного профиля нет — схема базы не готова")
        return found

    # ── действия администратора ──────────────────────────────────────────────
    def create(self, name: Name, device_limit: DeviceLimit, kind: PeriodKind | None = None,
               traffic_limit: Bytes = Bytes(0)) -> Created:
        terms = self._terms
        if (kind is not None or traffic_limit) and terms is None:
            raise RuntimeError("срок и предел нового профиля задаются портом сборки — его нет")
        with self._store.tx(immediate=True):
            profile = self._profiles.new(name, device_limit)
            invite = self._identity.code_issue("profile", profile)
            # срок и предел — той же транзакцией: отказ модуля подписок (вида периода нет) отменяет и профиль
            if terms is not None and kind is not None:
                try:
                    terms.start(profile, kind)
                except ApiError as e:
                    if e.name != "failed" or e.data.get("why") != KIND:
                        raise
                    # слова отказа называют вид периода — его знает только этот вызов
                    raise ApiError("failed", {"why": KIND, "kind": str(kind)}) from None
            if terms is not None and traffic_limit:
                terms.limit(profile, traffic_limit)
            row = self._must(profile)
        return Created(profile=self._profile(row, None), invite=invite)

    def invite(self, profile: ProfileId) -> Issued:
        with self._store.tx(immediate=True):
            if self._must(profile)["activation_status"] != "pending":
                raise _failed(ACTIVE)
            return self._identity.code_issue("profile", profile)

    def name_put(self, profile: ProfileId, name: Name) -> Profile:
        with self._store.tx(immediate=True):
            self._must(profile)
            self._store.name_put(profile, name)
            return self._profile(self._must(profile), self._admin_id())

    def limit_put(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool = False,
                  plain: bool = False) -> Profile:
        with self._store.tx(immediate=True):
            before = self._must(profile)
            self._store.limit_put(profile, device_limit)
            after = self._profile(self._must(profile), self._admin_id())
        if notify and int(before["device_limit"]) != int(device_limit):
            self._limit_said(profile, str(before["name"]), int(before["device_limit"]), int(device_limit), plain)
        return after

    def _limit_said(self, profile: ProfileId, name: str, before: int, after: int, plain: bool) -> None:
        """«Изменено число мест» владельцу — после записи; профиль администратора правку видит
        на экране, у кого аккаунта в чате нет — тому и прежде не писали. `plain` — без кнопки
        «💳 Подписка»: место добавлено под новое устройство, а не правкой условий."""
        people, events = self._people, self._events
        if people is None or events is None or people.admin(profile):
            return
        to = people.to(profile, "user")
        if to is None:
            return
        events.emit(ev.evt_profile_terms_changed, "device_limit",
                    {"profile": {"id": int(profile), "name": name}, "before": before, "after": after}, to=[to],
                    actions=[] if plain else None)

    def remove(self, profile: ProfileId) -> Removed:
        with self._store.snapshot():
            row = self._must(profile)
            admin = self._admin_id()
        if row["is_service"] or (admin is not None and row["participant_id"] == admin):
            raise _failed(SERVICE)
        kept: list[DeviceId] = []
        gone: list[DeviceRemoved] = []
        for device in self._devices.of_profile(profile):
            try:
                gone.append(self._devices.remove(device))
            except ApiError:
                kept.append(device)                      # пир остался в ядре — запись о нём нужна
        # снятые сняты в любом случае: их держатели узнают сразу, иначе при частичном отказе
        # VPN у них просто гаснет без объяснений
        self._gone_said(gone)
        if kept:
            return Removed(done=False, kept=kept, gone=gone)
        with self._store.tx(immediate=True):
            now = self._store.get(profile)
            if now is not None:
                participant = now["participant_id"]
                self._profiles.drop(profile, DELETED)
                self._identity.code_drop("profile", profile)
                if participant is not None:
                    self._identity.participant_drop(int(participant))
        return Removed(done=True, kept=[], gone=gone)

    def _gone_said(self, gone: Sequence[DeviceRemoved]) -> None:
        """Держателю каждого снятого устройства — «администратор удалил устройство»; у кого
        аккаунта в чате нет, тому и прежде не писали."""
        people, events = self._people, self._events
        if people is None or events is None:
            return
        for removed in gone:
            if removed.holder is None:
                continue
            to = people.to(removed.holder, "holder")
            if to is not None:
                events.emit(ev.evt_device_removed, "profile_deleted",
                            {"device": {"id": int(removed.device), "name": str(removed.name)}}, to=[to])

    # ── для модулей агента ───────────────────────────────────────────────────
    def admin_ensure(self) -> Profile:
        with self._store.tx(immediate=True):
            admin = self._admin_id()
            if admin is None:
                raise _failed(NO_ADMIN)
            row = self._store.of_participant(admin)
            if row is None:
                profile = self._profiles.new(ADMIN_NAME, 0)
                self._store.activate(profile, admin)
                row = self._must(profile)
                log.info("профиль администратора %d заведён участнику %d", profile, admin)
            return self._profile(row, admin)

    def holder_ensure(self, participant: ParticipantId, name: Name) -> Profile:
        with self._store.tx(immediate=True):
            row = self._store.of_participant(participant)
            if row is None:
                profile = self._profiles.guest_new(name)
                self._store.participant_put(profile, participant)
                row = self._must(profile)
            return self._profile(row, self._admin_id())

    def mask_put(self, profile: ProfileId, add: Reasons, drop: Reasons) -> Reasons:
        after = self._store.mask(profile, mask_of(add), _ALL & ~mask_of(drop))
        return [] if after is None else reasons_of(after)

    def claimed(self, claimed: Claimed) -> None:
        target = claimed.target
        if claimed.purpose != "profile" or target is None:
            raise _failed(TARGET_GONE)
        with self._store.tx(immediate=True):
            mine = self._store.of_participant(claimed.participant)
            if mine is not None and mine["kind"] != "guest":
                raise _failed(HAS_ACCESS)
            row = self._store.get(target)
            if row is None or row["is_service"] or row["activation_status"] != "pending":
                raise _failed(TARGET_GONE)               # приглашение у профиля, который его уже не ждёт
            if mine is not None:
                self._upgrade(int(mine["id"]), target)
            self._store.activate(target, claimed.participant)

    def _upgrade(self, holder: int, target: int) -> None:
        """Держатель становится владельцем: все переданные ему устройства — его,
        сколько бы мест ни было («3 из 2» честно), места прежнему владельцу
        возвращаются, распоряжаться ими он больше не может; пиры в ядре те же.
        Профиль-держатель закрывается, его участник остаётся — он и активирует
        профиль-цель."""
        for device in self._devices.held(holder):
            self._devices.rehome(device, target)
            self._blocks.device_follow(device)
        self._profiles.routing_move(holder, target)
        self._profiles.drop(holder, UPGRADED)
