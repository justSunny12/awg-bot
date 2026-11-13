"""ops.py — исполнение договора модуля blocks: причины блокировки и доступ в ядре.

Доступ в ядре идёт за итоговой маской: закрывается с первой причиной, открывается
только когда сняты все. Маску пишет её владелец одной записью с побитовой
операцией (порты `mask_put`) — поэтому две причины, поставленные из двух потоков,
не затирают друг друга, а решение «открыть» принимается по маске после записи.

Обращение к службе хоста (закрыть или открыть адрес) — вне транзакции базы:
замок записи на всё время её ответа держал бы базу. Отказ службы хоста при
записанной причине — не отказ операции: расхождение маски и ядра вернёт сверка
блокировок.

Снятие ручных причин профиля — составное: приостановка администратора (модуль
подписок), причины профиля, причины устройств. Его записи идут одной
транзакцией (`_whole`), а адреса, с которых снята последняя причина, копятся и
открываются в ядре после коммита: отказ посередине откатывает всё записанное,
ядро не тронуто.

В окне переезда у устройства две записи и два пира: причина ставится и
снимается на обоих — заблокировать один, оставив второй, значит подарить доступ.

О ручной блокировке и её снятии модуль говорит людям сам (`_say`) — событиями после
действия, по тому же перечню «кому», что отдаёт ответом.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Final, Iterator, Protocol

from awgbot.agent.access.model import OWNER, DeviceId, ProfileId, Who
from awgbot.agent.blocks import _say
from awgbot.agent.blocks.api import Pauses
from awgbot.agent.blocks.model import (ADMIN_PROFILE, GATEWAY, HIDDEN, NO_DEVICE, NO_PROFILE, REASON, Blocked, By,
                                       ManualDevice, ManualProfile, ManualProfiles, PauseDays, Reason, Reasons, Tell,
                                       What, mask_of)
from awgbot.agent.blocks.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users.api import People
from awgbot.agent.users.model import Profile
from awgbot.proto.errors import ApiError

UNBLOCKED: Final = "unblocked"                           # причина архива: снята последняя причина профиля
# ручные причины профиля, которые устройство получает от владельца и с переездом не теряет:
# на устройстве их не отличить от поставленных на нём самом
_PROFILE_MANUAL: Final[tuple[ManualProfile, ...]] = ("admin_silent", "admin_notified")
# следствия подписки и предела профиля: на устройстве они всегда от владельца
_FROM_OWNER: Final[tuple[Reason, ...]] = ("expiry", "traffic_profile", "paused")
# приостановки, которые ставит администратор (вместе с блокировкой профиля): их снятие блокировки
# и закрывает; приостановку самого владельца оно не трогает
_ADMIN_PAUSES: Final[tuple[str, ...]] = ("admin_fixed", "admin_open")


def _failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


def _denied(why: str) -> ApiError:
    return ApiError("denied", {"why": why})


@dataclass(frozen=True)
class Look:
    """Устройство глазами модуля блокировок: чьё, у кого, в слоте ли шлюза, какие
    на нём причины, какой адрес закрывать в ядре."""
    device: DeviceId
    owner: ProfileId
    holder: ProfileId | None
    gateway: bool
    reasons: tuple[Reason, ...]
    address: str


class Devices(Protocol):
    """Устройства — порт к модулю устройств, отдаёт сборка."""

    def look(self, device: DeviceId) -> Look | None:
        """Устройство; нет его — `None`."""

    def pair(self, device: DeviceId) -> list[Look]:
        """Устройство и его двойник переезда — в порядке «сам, второй»; вне окна переезда — одно."""

    def of_profile(self, profile: ProfileId) -> list[DeviceId]:
        """Устройства владельца, по одному на устройство."""

    def mask_put(self, device: DeviceId, add: Reasons, drop: Reasons) -> Reasons:
        """Маска причин устройства одной записью; ответ — причины после неё."""


class Users(Protocol):
    """Профили — порт к модулю профилей."""

    def get(self, profile: ProfileId) -> Profile:
        """Профиль; нет — `failed{why: no_profile}`."""

    def mask_put(self, profile: ProfileId, add: Reasons, drop: Reasons) -> Reasons:
        """Маска причин профиля одной записью; ответ — причины после неё."""


class Gate(Protocol):
    """Доступ адреса в ядре — служба хоста. `False` — служба хоста отказала
    (почему — в журнале исполнителя порта)."""

    def close(self, address: str) -> bool:
        """Закрыть адрес (повтор — без изменений)."""

    def open(self, address: str) -> bool:
        """Открыть адрес (повтор — без изменений)."""


class Standing(Protocol):
    """Состояние подписки профиля — порт к модулю подписок."""

    def expired(self, profile: ProfileId) -> bool:
        """Срок подписки вышел."""

    def paused(self, profile: ProfileId) -> bool:
        """Подписка приостановлена сейчас."""


class Blocks:
    def __init__(self, kernel: Kernel, *, clock: Clock, users: Users, devices: Devices, gate: Gate,
                 pauses: Callable[[], Pauses], standing: Standing, who: Callable[[], Who],
                 actor: Callable[[], str | None] = call_actor, events: Emitter | None = None,
                 people: People | None = None) -> None:
        """`who` — кто действует в этом вызове (модуль прав): по нему решается,
        кто закрыл (`By`) и кому о своём же действии не говорить. `events` и
        `people` — куда и кому говорить; сборка без них людям не говорит. `pauses` —
        модуль подписок на момент вызова: он собирается после этого модуля. Остальное —
        порты соседей (их описание — у классов портов выше)."""
        self._store: Final = Store(kernel)
        self._clock: Final = clock
        self._users: Final = users
        self._devices: Final = devices
        self._gate: Final = gate
        self._pauses: Final = pauses
        self._standing: Final = standing
        self._who: Final = who
        self._actor: Final = actor
        self._say: Final = _say.Say(events, people)
        self._held: Final = threading.local()            # адреса, ждущие коммита составного действия, — на поток

    # ── общее ────────────────────────────────────────────────────────────────
    @contextmanager
    def _whole(self) -> Iterator[None]:
        """Составное действие — одной транзакцией с замком записи с первой строки, а доступ в
        ядре — после её коммита: отказ посередине откатывает записи всех модулей (и слова,
        которые они уже положили в очередь событий), а ядро остаётся каким было. Открывать
        адрес внутри транзакции нельзя и по второй причине — замок записи ждал бы ответа
        службы хоста. Вложенное в такое же действие — его часть."""
        if getattr(self._held, "open", None) is not None:
            yield
            return
        waiting: list[Look] = []
        self._held.open = waiting
        try:
            with self._store.tx(immediate=True):
                yield
        finally:
            self._held.open = None
        for peer in waiting:
            # пока шла транзакция, на пир могла лечь новая причина — тогда он закрыт по праву;
            # записи уже нет — открыть всё равно: осиротевшая блокировка закрыла бы будущего
            # владельца адреса
            fresh = self._devices.look(peer.device)
            if fresh is None or not fresh.reasons:
                self._gate.open(peer.address)

    def _open(self, peer: Look) -> None:
        """Снята последняя причина пира: открыть адрес — сразу или, в составном действии,
        после его коммита."""
        waiting: list[Look] | None = getattr(self._held, "open", None)
        if waiting is None:
            self._gate.open(peer.address)
        else:
            waiting.append(peer)

    def _look(self, device: DeviceId) -> Look:
        look = self._devices.look(device)
        if look is None:
            raise _failed(NO_DEVICE)
        return look

    def _reasons(self, device: DeviceId) -> list[Reason]:
        look = self._devices.look(device)
        return [] if look is None else list(look.reasons)

    @staticmethod
    def _by(who: Who, look: Look, reason: ManualDevice) -> By:
        """Кто действует на устройстве. Своё устройство — владелец, даже у
        администратора: о блокировке своего устройства «администратором» ему не
        скажешь. Ни своё, ни переданное, и не администратор — цель чужая."""
        if who.profile is not None and who.profile == look.owner:
            by: By = "owner"
        elif who.holder is not None and who.holder == look.holder:
            by = "holder"
        elif "admin" in who.roles:
            by = "admin"
        else:
            raise _denied(OWNER)
        if reason != "user" and "admin" not in who.roles:
            raise _denied(REASON)
        return by

    @staticmethod
    def _skip(who: Who, tell: list[Tell]) -> list[Tell]:
        """Тому, кто действует, о его же действии не говорят: итог он видит сам."""
        mine = {p for p in (who.profile, who.holder) if p is not None}
        return [t for t in tell if t.to not in mine]

    @staticmethod
    def _sides(look: Look, what: What, by: By) -> list[Tell]:
        out = [Tell(to=look.owner, side="owner", what=what, by=by, device=look.device)]
        if look.holder is not None:
            out.append(Tell(to=look.holder, side="holder", what=what, by=by, device=look.device))
        return out

    # ── вручную ──────────────────────────────────────────────────────────────
    def device_block(self, device: DeviceId, reason: ManualDevice, notify: bool = True) -> Blocked:
        look = self._look(device)
        if look.gateway:
            raise _failed(GATEWAY)
        who = self._who()
        by = self._by(who, look, reason)
        seen = self._say.seen(device) if notify else None
        changed = self.device_put(device, reason, True)
        tell = self._skip(who, self._sides(look, "device_blocked", by) if notify else [])
        self._say.device(tell, seen, blocked=True, by_admin=self._actor() is not None)
        return Blocked(reasons=self._reasons(device), changed=changed, tell=tell)

    def device_unblock(self, device: DeviceId, reason: ManualDevice, notify: bool = True) -> Blocked:
        look = self._look(device)
        who = self._who()
        by = self._by(who, look, reason)
        seen = self._say.seen(device) if notify else None
        changed = self.device_put(device, reason, False)
        after = self._reasons(device)
        tell = self._skip(who, self._sides(look, "device_unblocked", by) if notify and not after else [])
        self._say.device(tell, seen, blocked=False, by_admin=self._actor() is not None)
        return Blocked(reasons=after, changed=changed, tell=tell)

    def profile_block(self, profile: ProfileId, reason: ManualProfile, notify: bool = True,
                      pause: PauseDays | None = None) -> Blocked:
        before = self._users.get(profile)
        if before.service or before.admin:
            raise _failed(ADMIN_PROFILE)
        who = self._who()
        ref, lent = self._say.lent(profile, self._devices.of_profile(profile)) if notify else ({}, {})
        self.profile_put(profile, reason, True)
        if pause is not None:
            # приостановка — до разноса по устройствам: причина `paused` ложится туда же тем же проходом
            self._pauses().pause_admin(profile, pause)
            self.profile_put(profile, "paused", True)
        tell: list[Tell] = []
        for device in self._devices.of_profile(profile):
            look = self._devices.look(device)
            self.device_put(device, reason, True)
            if pause is not None:
                self.device_put(device, "paused", True)
            if notify and look is not None and look.holder is not None:
                tell.append(Tell(to=look.holder, side="holder", what="device_blocked", by="admin", device=device))
        if notify:
            tell.append(Tell(to=profile, side="owner", what="profile_blocked", by="admin", device=None))
        after = self._users.get(profile).blocked
        tell = self._skip(who, tell)
        self._say.profile(tell, ref, lent, blocked=True)
        return Blocked(reasons=after, changed=set(after) != set(before.blocked), tell=tell)

    def profile_unblock(self, profile: ProfileId, reasons: ManualProfiles) -> Blocked:
        before = self._users.get(profile)
        # только то, что на профиле стоит: снятие причины, которой нет, не закрывает приостановку
        # и не говорит «разблокировано» тем, кого не блокировали
        todo = [r for r in _PROFILE_MANUAL if r in reasons and r in before.blocked]
        if not todo:
            return Blocked(reasons=list(before.blocked), changed=False, tell=[])
        who = self._who()
        ref, lent = self._say.lent(profile, self._devices.of_profile(profile))
        tell: list[Tell] = []
        with self._whole():
            self._resume(profile)
            for reason in todo:
                # о скрытой причине пользователь и держатель не знали — о её снятии им не говорят
                tell.extend(self._lift(profile, reason, notify=reason not in HIDDEN))
            after = self._users.get(profile).blocked
        tell = self._skip(who, tell)
        self._say.profile(tell, ref, lent, blocked=False)
        return Blocked(reasons=after, changed=set(after) != set(before.blocked), tell=tell)

    def _resume(self, profile: ProfileId) -> None:
        """Идущую приостановку администратора снимает модуль подписок — до причин и один раз
        на всё действие: держателям о ней его слова («доступ снова активен» после паузы), слово
        о снятой блокировке их от снятия приостановки не отличает. Владельцу — нет: о снятии
        блокировки ему скажет это действие."""
        pauses = self._pauses()
        try:
            pause = pauses.get(profile).pause
        except ApiError as e:
            if e.name != "failed":
                raise
            return                                       # подписки у профиля нет — снимать нечего
        if pause is None or pause.mode not in _ADMIN_PAUSES:
            return
        try:
            pauses.resume(profile, by="admin")
        except ApiError as e:
            if e.name != "failed":                       # приостановку успели снять — причины снимаются дальше
                raise

    def _lift(self, profile: ProfileId, reason: ManualProfile, *, notify: bool) -> list[Tell]:
        """Одна ручная причина — с профиля и его устройств; ответ — кому сказать: держателям
        и владельцу, у кого причин не осталось вовсе."""
        tell: list[Tell] = []
        self.profile_put(profile, reason, False)
        for device in self._devices.of_profile(profile):
            look = self._devices.look(device)
            self.device_put(device, reason, False)
            if notify and look is not None and look.holder is not None and not self._reasons(device):
                tell.append(Tell(to=look.holder, side="holder", what="device_unblocked", by="admin", device=device))
        if notify and not self._users.get(profile).blocked:
            tell.append(Tell(to=profile, side="owner", what="profile_unblocked", by="admin", device=None))
        return tell

    # ── следствия подписки и трафика ─────────────────────────────────────────
    def device_put(self, device: DeviceId, reason: Reason, on: bool) -> bool:
        look = self._devices.look(device)
        if look is None or (on and look.gateway):
            return False                                 # шлюз не блокируется ни одной причиной
        if (reason in look.reasons) == on:
            return False
        for peer in self._devices.pair(device):
            if on:
                self._devices.mask_put(peer.device, [reason], [])
                self._gate.close(peer.address)
            elif not self._devices.mask_put(peer.device, [], [reason]):
                self._open(peer)                         # снята последняя причина этого пира
        return True

    def profile_put(self, profile: ProfileId, reason: Reason, on: bool) -> bool:
        try:
            before = self._users.get(profile).blocked
        except ApiError as e:
            if e.data.get("why") != NO_PROFILE:
                raise
            return False
        if on:
            self._users.mask_put(profile, [reason], [])
            return reason not in before
        after = self._users.mask_put(profile, [], [reason])
        if before and not after:
            self._store.archive(profile, mask_of(before), UNBLOCKED, self._clock.moment())
        return reason in before

    def _owed(self, owner: Profile) -> list[Reason]:
        """Причины, которые профиль раздаёт своим устройствам: ручные блокировки
        профиля, исчерпанный предел профиля, истёкшая подписка, приостановка."""
        wanted: list[Reason] = [r for r in _PROFILE_MANUAL if r in owner.blocked]
        if "traffic_profile" in owner.blocked:
            wanted.append("traffic_profile")
        if self._standing.expired(owner.id):
            wanted.append("expiry")
        if self._standing.paused(owner.id) or "paused" in owner.blocked:
            wanted.append("paused")
        return wanted

    def _owner(self, profile: ProfileId) -> Profile | None:
        try:
            return self._users.get(profile)
        except ApiError as e:
            if e.data.get("why") != NO_PROFILE:
                raise
            return None

    def device_inherit(self, device: DeviceId) -> list[Reason]:
        look = self._devices.look(device)
        if look is None:
            return []
        owner = self._owner(look.owner)
        if owner is None or owner.service:
            return list(look.reasons)                    # служебный профиль причин не раздаёт
        for reason in self._owed(owner):                 # только ставятся: у нового устройства снимать нечего
            self.device_put(device, reason, True)
        return self._reasons(device)

    # ── для модуля устройств: не операции договора ───────────────────────────
    def owed(self, profile: ProfileId) -> list[Reason]:
        """С какими причинами рождается новое устройство профиля — те же, что
        ставит `device_inherit`. Модуль устройств пишет их вместе с записью: упади
        процесс между записью и наследованием — устройство закрытого профиля
        иначе осталось бы открытым, а такты причины профиля заново не раздают.
        Служебный профиль причин не раздаёт; профиля нет — пусто."""
        owner = self._owner(profile)
        return [] if owner is None or owner.service else self._owed(owner)

    def device_moved(self, device: DeviceId, donor: Reasons) -> list[Reason]:
        """Устройство перевели другому владельцу: причины, полученные от прежнего
        (`donor` — причины его профиля до перевода), уходят, причины нового
        ложатся по правилу нового устройства. От владельца устройство получает
        следствия подписки и предела профиля — их снимает и ставит только
        переход, такты их заново не раздают: истечение — при смене статуса,
        предел профиля — до отметки исчерпания. Ручная причина профиля на
        устройстве неотличима от поставленной на нём самом и уходит, только
        если она есть у профиля прежнего владельца (так же её снимает
        разблокировка профиля); собственные причины устройства — предел
        устройства, закрытие пользователем — остаются. Сначала ставятся новые,
        потом снимаются прежние: доступ не открывается и на миг, если закрыт и
        у нового владельца. Новый владелец — служебный профиль: ничего не
        меняется. Ответ — причины после операции."""
        look = self._devices.look(device)
        if look is None:
            return []
        owner = self._owner(look.owner)
        if owner is None or owner.service:
            return list(look.reasons)
        wanted = self._owed(owner)
        stale: list[Reason] = [*_FROM_OWNER, *(r for r in _PROFILE_MANUAL if r in donor)]
        for reason in wanted:
            self.device_put(device, reason, True)
        for reason in stale:
            if reason not in wanted:
                self.device_put(device, reason, False)
        return self._reasons(device)

    def device_follow(self, device: DeviceId) -> list[Reason]:
        look = self._devices.look(device)
        if look is None:
            return []
        try:
            owner = self._users.get(look.owner)
        except ApiError as e:
            if e.data.get("why") != NO_PROFILE:
                raise
            return list(look.reasons)
        # следствия подписки остались у прежнего владельца — на устройстве они по новому
        self.device_put(device, "expiry", self._standing.expired(owner.id))
        self.device_put(device, "paused", self._standing.paused(owner.id))
        return self._reasons(device)
