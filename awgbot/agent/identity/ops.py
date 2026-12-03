"""ops.py — исполнение договора модуля identity.

Каждое действие — транзакция с замком записи с первой строки: решение («код у цели есть»,
«привязка ничья», «администратор назначен») принимается по прочитанному и сразу записывается,
параллельный вызов его не опередит. Чтения одного ответа (участник, его роли и привязки) — под
снимком.

Код уходит только в ответ выпуска: ни в журнал, ни в отказ, ни в текст исключения.

Участник, у которого появилась роль `admin`, получает профиль администратора в той же транзакции
(порт `AdminProfile`): откат снимает и его.

Тот, чьи права изменились, узнаёт об этом сигналом (`access.changed`), выпущенным в транзакции
записи: при откате сигнала нет.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Mapping

from awgbot.agent.access.model import ParticipantId
from awgbot.agent.identity import admin as admins
from awgbot.agent.identity import claim as claims
from awgbot.agent.identity import codes, rows, seen as marks
from awgbot.agent.identity._say import Say
from awgbot.agent.identity.needs import AdminProfile, Completes
from awgbot.agent.identity.model import (ADMIN_CODE_S, ADMIN_EXISTS, ADMIN_FIRST_CODE_S, NO_ADMIN, NO_PARTICIPANT,
                                         Adapter, AdminMode, BindingRef, Bindings, Claimed, Code, Handle, Issued,
                                         Label, Participant, Provider, Purpose, StaleLimit, Subject, TargetId,
                                         TargetPurpose)
from awgbot.agent.identity.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Bind
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent")


class Identity:
    def __init__(self, store: Store, *, clock: Clock, actor: Callable[[], str | None], say: Say,
                 completes: Mapping[TargetPurpose, Bind[Completes]], admin_profile: Bind[AdminProfile],
                 new_code: Callable[[Purpose], str] = codes.new_code) -> None:
        self._store: Final = store
        self._clock: Final = clock
        self._actor: Final = actor
        self._say: Final = say
        self._issue: Final = new_code
        self._admin_profile: Final = admin_profile
        self._claiming: Final = claims.Claiming(store=store, clock=clock, completes=dict(completes), say=say,
                                                admin_profile=admin_profile)

    # ── кто это ──────────────────────────────────────────────────────────────
    def of_binding(self, provider: Provider, subject: Subject) -> Participant | None:
        with self._store.snapshot():
            return rows.participant(self._store, self._store.owner(provider, subject))

    def get(self, participant: ParticipantId) -> Participant:
        with self._store.snapshot():
            found = rows.participant(self._store, participant)
        if found is None:
            raise rows.failed(NO_PARTICIPANT)
        return found

    def admin(self) -> Participant | None:
        with self._store.snapshot():
            return rows.participant(self._store, self._store.admin())

    def stale(self, provider: Provider, before: Moment, limit: StaleLimit = 100) -> list[BindingRef]:
        return marks.stale(self._store, self._clock, provider, str(before), int(limit))

    def label_refresh(self, provider: Provider, subject: Subject, label: Label, handle: Handle) -> bool:
        return marks.label_refresh(self._store, self._clock, provider, subject, label, handle)

    # ── коды ─────────────────────────────────────────────────────────────────
    def claim(self, code: Code, label: Label = "", handle: Handle = "", adapter: Adapter | None = None) -> Claimed:
        return claims.claim(self._claiming, self._actor(), code, label, handle, adapter)

    def _new_code(self, purpose: Purpose) -> tuple[str, str]:
        """Код и его хэш; хэш живого кода не повторяется — совпал, выпускаем другой."""
        while True:
            code = self._issue(purpose)
            sha = codes.digest(code)
            if self._store.claim(sha) is None:
                return code, sha

    def code_issue(self, purpose: TargetPurpose, target: TargetId) -> Issued:
        with self._store.tx(immediate=True):
            self._store.claim_drop_target(purpose, target)
            code, sha = self._new_code(purpose)
            self._store.claim_put(sha, purpose, target, "", None, self._actor() or "", self._clock.moment())
        return Issued(code=code, expires_at=None)

    def code_drop(self, purpose: TargetPurpose, target: TargetId) -> bool:
        with self._store.tx(immediate=True):
            return self._store.claim_drop_target(purpose, target)

    def code_retarget(self, purpose: TargetPurpose, source: TargetId, target: TargetId) -> bool:
        with self._store.tx(immediate=True):
            row = self._store.claim_of(purpose, source)
            if row is None:
                return False
            if source != target:
                self._store.claim_drop_target(purpose, target)
                self._store.claim_retarget(str(row["code_sha256"]), target)
            return True

    def code_live(self, purpose: TargetPurpose, target: TargetId) -> bool:
        row = self._store.claim_of(purpose, target)
        return row is not None and (row["expires_at"] is None or not self._clock.passed(str(row["expires_at"])))

    def codes_live(self, purpose: TargetPurpose) -> list[TargetId]:
        return sorted(int(r["target_id"]) for r in self._store.claims_of(purpose)
                      if r["expires_at"] is None or not self._clock.passed(str(r["expires_at"])))

    def admin_code(self, mode: AdminMode) -> Issued:
        with self._store.tx(immediate=True):
            named = admins.appointed(self._store, self._store.admin())
            if mode == "first" and named:
                raise rows.failed(ADMIN_EXISTS)
            if mode != "first" and not named:
                raise rows.failed(NO_ADMIN)
            self._store.claim_drop_admin()
            code, sha = self._new_code("admin")
            # выданный установщиком первый код можно ввести позже; «добавить» и «заменить» — сразу
            expires = self._clock.after(ADMIN_FIRST_CODE_S if mode == "first" else ADMIN_CODE_S)
            self._store.claim_put(sha, "admin", None, mode, expires, self._actor() or "", self._clock.moment())
        log.info("код администратора (%s) выпущен до %s", mode, expires)
        return Issued(code=code, expires_at=expires)

    # ── привязки и роли ──────────────────────────────────────────────────────
    def admin_ensure(self) -> Participant:
        with self._store.tx(immediate=True):
            found, made = admins.ensure(self._store, self._clock)
            if made:
                self._admin_profile.get()()             # роль появилась — профиль в той же транзакции
                self._say.changed()
            return found

    def admin_put(self, bindings: Bindings) -> Participant:
        with self._store.tx(immediate=True):
            fresh = self._store.admin() is None
            done = admins.put(self._store, self._clock, list(bindings))
            if fresh:
                self._admin_profile.get()()             # роль появилась — профиль в той же транзакции
            self._say.changed()
            return done

    def seen(self, provider: Provider, subject: Subject, label: Label, handle: Handle, adapter: Adapter) -> bool:
        return marks.seen(self._store, self._clock, self._actor(), provider, subject, label, handle, adapter)

    def participant_drop(self, participant: ParticipantId) -> bool:
        with self._store.tx(immediate=True):
            if self._store.participant(participant) is None or self._store.roles(participant):
                return False
            self._store.participant_drop(participant)
            self._say.changed()
            return True


__all__ = ["Identity"]
