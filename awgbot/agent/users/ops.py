"""ops.py — исполнение договора модуля users: строка профиля.

Каждое действие — транзакция с замком записи с первой строки: решение («профиль ждёт приглашения»,
«у участника своего профиля нет») принимается по прочитанному и сразу записывается. Чтения одного
ответа — под снимком.

Профиль уходит одной транзакцией: сначала свои строки по нему убирают соседи (порт `Dependents`, в
порядке слоёв), затем снимок в историю и сама строка. Устройства профиля снимает сценарий заранее
(пиры в ядре транзакцией не откатываются); устройство, оставшееся у профиля, держит строку внешним
ключом — отказ базы переводится в `failed{not_empty}`, и всё снятое соседями возвращается откатом.
"""
from __future__ import annotations

import builtins  # в классе имя `list` занято операцией: встроенный тип — `builtins.list`
import logging
import threading
from typing import Final

from awgbot.agent.access.model import ParticipantId, ProfileId
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import BindingRef, Issued, Participant
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.users._say import Say
from awgbot.agent.users.needs import Dependents
from awgbot.agent.users.model import (ACTIVE, HAS_ACCESS, NO_ADMIN, NO_PROFILE, NOT_EMPTY, SERVICE, TARGET_GONE,
                                      Created, DeviceLimit, Kind, Leaving, Name, Order, Owned, PageLimit, Person,
                                      Profile, ProfileSet, Recipient, Recipients, State, Title)
from awgbot.agent.users.store import Row, Store
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Page

log = logging.getLogger("awgbot.agent")


def failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


def _participant(identity: identity_api.Api, pid: int | None) -> Participant | None:
    """Участник профиля; номера нет или участника уже не найти — `None`."""
    if pid is None:
        return None
    try:
        return identity.get(pid)
    except ApiError as e:
        if e.name != "failed":
            raise
        return None


class Users:
    def __init__(self, store: Store, *, clock: Clock, identity: identity_api.Api, say: Say,
                 dependents: Bind[tuple[Dependents, ...]]) -> None:
        self._store: Final = store
        self._clock: Final = clock
        self._identity: Final = identity
        self._say: Final = say
        self._dependents: Final = dependents
        # Номер служебного профиля: заводится один раз шагом старта, снять его операции не дают, а копию
        # восстанавливают вне процесса при остановленном агенте — первое удачное чтение верно до конца
        # процесса, и чтения устройств, зовущие `service()` на каждый ответ, базу ради него не открывают.
        self._service_id: ProfileId | None = None
        self._service_lock: Final = threading.Lock()   # одно чтение и при вызовах из разных потоков

    # ── строки — в типы договора ─────────────────────────────────────────────
    def _admin_id(self) -> int | None:
        admin = self._identity.admin()
        return None if admin is None else int(admin.id)

    @staticmethod
    def _profile(row: Row, admin: int | None) -> Profile:
        kind: Kind = "guest" if row["kind"] == "guest" else "owner"
        state: State = "active" if row["activation_status"] == "active" else "pending"
        participant = None if row["participant_id"] is None else int(row["participant_id"])
        return Profile(id=int(row["id"]), name=str(row["name"]), kind=kind, service=bool(row["is_service"]),
                       admin=participant is not None and participant == admin, state=state,
                       participant=participant, device_limit=int(row["device_limit"]),
                       created_at=Moment(str(row["created_at"])))

    def _must(self, profile: int) -> Row:
        row = self._store.get(profile)
        if row is None:
            raise failed(NO_PROFILE)
        return row

    def _person(self, row: Row | None, profile: int, admin: int | None) -> Person:
        if row is None:
            return Person(profile=profile, name="", participant=None, label="", reachable=False, admin=False,
                          service=False)
        pid = None if row["participant_id"] is None else int(row["participant_id"])
        found = _participant(self._identity, pid)
        chat = None if found is None else found.chat
        return Person(profile=int(row["id"]), name=str(row["name"]), participant=pid,
                      label="" if chat is None else str(chat.label), reachable=chat is not None,
                      admin=pid is not None and pid == admin, service=bool(row["is_service"]))

    # ── чтение ───────────────────────────────────────────────────────────────
    def get(self, profile: ProfileId) -> Profile:
        with self._store.snapshot():
            return self._profile(self._must(profile), self._admin_id())

    def list(self, order: Order = "name", after: int = 0, limit: PageLimit = 50) -> Page[Profile]:
        # курсор: у `name` — сколько профилей уже отдано, у `created` — номер последнего отданного
        size = max(1, int(limit))
        start = max(0, int(after))
        with self._store.snapshot():
            admin = self._admin_id()
            if order == "created":
                rows = self._store.page_by_id(start, size + 1)
            else:
                rows = self._store.page_by_name(admin, start, size + 1)
            items = tuple(self._profile(r, admin) for r in rows[:size])
        more = len(rows) > size and bool(items)
        if not more:
            return Page(items=items, next=None)
        return Page(items=items, next=items[-1].id if order == "created" else start + len(items))

    def recipients(self, profiles: ProfileSet) -> Recipients:
        ids = sorted({int(p) for p in profiles})
        owns: dict[int, builtins.list[int]] = {}
        with self._store.snapshot():
            for row in self._store.many(ids):
                if row["is_service"] or row["participant_id"] is None:
                    continue
                owns.setdefault(int(row["participant_id"]), []).append(int(row["id"]))
            out: Recipients = []
            for pid in sorted(owns):
                found = _participant(self._identity, pid)
                bindings = [] if found is None else [
                    BindingRef(provider=b.provider, subject=b.subject, label=b.label, handle=b.handle)
                    for b in found.bindings]
                out.append(Recipient(participant=pid, profiles=sorted(owns[pid]), bindings=bindings))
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
            return Owned(own=None, guest=None, name="")
        pid, name = int(row["id"]), str(row["name"])
        if row["kind"] == "guest":
            return Owned(own=None, guest=pid, name=name)
        return Owned(own=pid, guest=None, name=name)

    def service(self) -> ProfileId:
        """Служебный профиль; номер постоянен за жизнь процесса. Отказ «нет» не запоминается: шаг старта
        может завести профиль позже."""
        with self._service_lock:
            if self._service_id is None:
                with self._store.snapshot():
                    found = self._store.service()
                if found is None:
                    raise RuntimeError("служебного профиля нет — шаг старта users.service_profile не исполнен")
                self._service_id = found
            return self._service_id

    def person(self, profile: ProfileId) -> Person:
        with self._store.snapshot():
            return self._person(self._store.get(profile), int(profile), self._admin_id())

    def owners(self) -> builtins.list[Profile]:
        with self._store.snapshot():
            admin = self._admin_id()
            return [self._profile(r, admin) for r in self._store.owners(admin)]

    # ── администратор ────────────────────────────────────────────────────────
    def invite(self, profile: ProfileId) -> Issued:
        with self._store.tx(immediate=True):
            if self._must(profile)["activation_status"] != "pending":
                raise failed(ACTIVE)
            return self._identity.code_issue("profile", profile)

    def name_put(self, profile: ProfileId, name: Name) -> Profile:
        with self._store.tx(immediate=True):
            self._must(profile)
            self._store.name_put(profile, str(name))
            return self._profile(self._must(profile), self._admin_id())

    def limit_put(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool = True) -> Profile:
        with self._store.tx(immediate=True):
            before = self._must(profile)
            self._store.limit_put(profile, int(device_limit))
            admin = self._admin_id()
            after = self._profile(self._must(profile), admin)
            if notify and int(before["device_limit"]) != int(device_limit):
                self._say.limit(self._person(before, int(profile), admin), str(before["name"]),
                                int(before["device_limit"]), int(device_limit), plain=False)
            return after

    # ── для модулей агента ───────────────────────────────────────────────────
    def create(self, name: Name, device_limit: DeviceLimit) -> Created:
        with self._store.tx(immediate=True):
            profile = self._store.insert(str(name), int(device_limit), self._clock.moment())
            invite = self._identity.code_issue("profile", profile)
            return Created(profile=self._profile(self._must(profile), self._admin_id()), invite=invite)

    def limit_raise(self, profile: ProfileId, device_limit: DeviceLimit, notify: bool) -> DeviceLimit:
        with self._store.tx(immediate=True):
            row = self._must(profile)
            before = int(row["device_limit"])
            # «без предела» не превращается в предел: место под устройство его не трогает
            if before == 0 or int(device_limit) <= before:
                return before
            self._store.limit_put(profile, int(device_limit))
            if notify:
                self._say.limit(self._person(row, int(profile), self._admin_id()), str(row["name"]), before,
                                int(device_limit), plain=True)
            return int(device_limit)

    def activate(self, profile: ProfileId, participant: ParticipantId) -> Profile:
        with self._store.tx(immediate=True):
            mine = self._store.of_participant(participant)
            if mine is not None and mine["kind"] != "guest":
                raise failed(HAS_ACCESS)
            row = self._store.get(profile)
            if row is None or row["is_service"] or row["activation_status"] != "pending":
                raise failed(TARGET_GONE)                # приглашение у профиля, который его уже не ждёт
            self._store.activate(profile, participant)
            self._say.changed()
            return self._profile(self._must(profile), self._admin_id())

    def remove(self, profile: ProfileId, why: Leaving = "deleted", heir: ProfileId | None = None) -> bool:
        with self._store.tx(immediate=True):
            row = self._store.get(profile)
            if row is None:
                return False
            admin = self._admin_id()
            pid = None if row["participant_id"] is None else int(row["participant_id"])
            if row["is_service"] or (pid is not None and pid == admin):
                raise failed(SERVICE)
            for one in self._dependents.get():
                one.profile_leaving(profile, why, heir)
            found = _participant(self._identity, pid)
            chat = None if found is None else found.chat
            who = None if chat is None else f"{chat.provider}:{chat.subject}"
            self._store.history_put(row, who, self._clock.moment(), why)
            if not self._store.delete(profile):
                raise failed(NOT_EMPTY)                  # у профиля остались устройства
            self._identity.code_drop("profile", profile)
            if pid is not None and why != "upgraded":
                self._identity.participant_drop(pid)     # с ролью участник остаётся — решает идентичность
            self._say.changed()
            return True

    def admin_ensure(self) -> Profile:
        with self._store.tx(immediate=True):
            admin = self._admin_id()
            if admin is None:
                raise failed(NO_ADMIN)
            row = self._store.of_participant(admin)
            if row is None:
                profile = self._store.insert("", 0, self._clock.moment(), state="active", participant=admin)
                row = self._must(profile)
                self._say.changed()
                log.info("профиль администратора %d заведён участнику %d", profile, admin)
            return self._profile(row, admin)

    def holder_ensure(self, participant: ParticipantId, name: Title) -> Profile:
        with self._store.tx(immediate=True):
            row = self._store.of_participant(participant)
            if row is None:
                profile = self._store.insert(str(name), 0, self._clock.moment(), kind="guest", state="active",
                                             participant=participant)
                row = self._must(profile)
                self._say.changed()
            return self._profile(row, self._admin_id())


__all__ = ["Users", "failed"]
