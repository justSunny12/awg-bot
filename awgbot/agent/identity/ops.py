"""ops.py — исполнение договора модуля identity.

Каждое действие — транзакция с замком записи с первой строки: решение
(«код у цели есть», «привязка ничья», «администратор назначен») принимается по
прочитанному и сразу записывается, параллельный вызов его не опередит. Чтения
одного ответа (участник, его роли и привязки) — под снимком.

Секреты — код, ключ, секрет ключа — уходят только в ответ выпуска: ни в
журнал, ни в отказ, ни в текст исключения.
"""
from __future__ import annotations

import hmac
import logging
from datetime import datetime, timedelta
from typing import Callable, Final, Mapping

from awgbot.agent.identity import admin as admins
from awgbot.agent.identity import claim as claims
from awgbot.agent.identity import codes, rows
from awgbot.agent.identity.api import Completes
from awgbot.agent.identity.model import (ADMIN_CODE_S, ADMIN_EXISTS, AWAY, KEY_UNKNOWN, NO_ADMIN, NO_PARTICIPANT,
                                         AdminMode, BindingRef, Claimed, Code, Handle, Issued, Key, KeyId,
                                         KeyIssued, KeyOwner, KeyText, Label, Participant, ParticipantId, Provider,
                                         Purpose, Subject, TargetId, TargetPurpose)
from awgbot.agent.identity.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.db import Kernel
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Actor

log = logging.getLogger("awgbot.agent")

# отметка «ключом пользовались» — не чаще раза в минуту: сверка ключа идёт на
# каждом привете, и запись на каждом сделала бы чтение писателем
KEY_USED_S: Final = 60
# сверка при неизвестном id идёт с тем же трудом, что и при известном
_NO_HASH: Final = "0" * 64




class Identity:
    def __init__(self, kernel: Kernel, *, clock: Clock, actor: Callable[[], str | None] = call_actor,
                 completes: Mapping[str, Completes], profiled: admins.Profiled | None = None,
                 peer_named: admins.PeerNamed | None = None,
                 refused: Callable[[BaseException], str | None] | None = None) -> None:
        """`actor` — кто действует в текущем вызове; `completes` — достройщики по
        назначению кода (`profile`, `holder`): назначения без достройщика код не
        открывает. `profiled` — есть ли у участника профиль (модуль профилей):
        без него участник, потерявший роль администратора второго сервера,
        остаётся — у него может быть профиль, и аккаунт такого участника код
        администратора не принимает. `peer_named` — какими привязками
        пара называет администратора второго сервера сейчас (модуль пары): замена
        аккаунтов администратора этого сервера не меняет того, кого сервер считает
        администратором второго, — названное применяется заново в той же транзакции.
        `refused` — отказ записи значит «решения этой базы сейчас пишет второй сервер
        пары»: ответ — его имя, иной отказ — `None` (модуль пары); код, предъявленный
        в такой момент, отвечает кодом отказа, а не сбоем: он жив, и его предъявят
        после возврата."""
        self._store: Final = Store(kernel)
        self._clock: Final = clock
        self._actor: Final = actor
        self._completes: Final = dict(completes)
        self._profiled: Final = profiled
        self._peer_named: Final = peer_named
        self._refused: Final = refused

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
            return rows.participant(self._store, self._store.holder("admin"))

    def peer_admin(self) -> Participant | None:
        with self._store.snapshot():
            return rows.participant(self._store, self._store.holder("peer_admin"))

    # ── коды ─────────────────────────────────────────────────────────────────
    def claim(self, code: Code, label: Label = "") -> Claimed:
        try:
            return claims.claim(self._store, self._clock, self._actor, self._completes, code, label=label,
                                after_admin=self._repin, profiled=self._profiled)
        except ApiError:
            raise
        except Exception as e:
            peer = self._refused(e) if self._refused is not None else None
            if peer is None:
                raise
            raise ApiError("failed", {"why": AWAY, "peer": peer}) from e

    def _new_code(self, purpose: Purpose) -> tuple[str, str]:
        """Код и его хэш; хэш живого кода не повторяется — совпал, выпускаем другой."""
        while True:
            code = codes.new_code(purpose)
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

    def admin_code(self, mode: AdminMode) -> Issued:
        with self._store.tx(immediate=True):
            named = admins.appointed(self._store, self._store.holder("admin"))
            if mode == "first" and named:
                raise rows.failed(ADMIN_EXISTS)
            if mode != "first" and not named:
                raise rows.failed(NO_ADMIN)
            self._store.claim_drop_admin()
            code, sha = self._new_code("admin")
            expires = self._clock.after(ADMIN_CODE_S)
            self._store.claim_put(sha, "admin", None, mode, expires, self._actor() or "", self._clock.moment())
        log.info("код администратора (%s) выпущен до %s", mode, expires)
        return Issued(code=code, expires_at=expires)

    # ── привязки и роли ──────────────────────────────────────────────────────
    def admin_put(self, bindings: list[BindingRef]) -> Participant:
        with self._store.tx(immediate=True):
            done = admins.put(self._store, self._clock, bindings)
            if self._repin():
                done = rows.must(self._store, done.id)
            return done

    def _repin(self) -> bool:
        """Привязки администратора этого сервера заменены (код «заменить», назначение без
        кода): аккаунт, которым пара называет администратора второго сервера, мог уйти
        вместе с ними — названное пары применяется заново. Отказ (аккаунты у разных
        участников) замену не отменяет: роль остаётся как есть, следующее слово пары
        повторит. True — роль применена заново."""
        if self._peer_named is None:
            return False
        refs = self._peer_named()
        if not refs:
            return False
        try:
            admins.peer_put(self._store, self._clock, refs, self._profiled)
        except ApiError as e:
            log.warning("администратор второго сервера после замены аккаунтов не применён заново: %s",
                        e.data.get("why") or e.name)
            return False
        return True

    def peer_admin_put(self, bindings: list[BindingRef]) -> Participant | None:
        with self._store.tx(immediate=True):
            return admins.peer_put(self._store, self._clock, bindings, self._profiled)

    def label_put(self, provider: Provider, subject: Subject, label: Label, handle: Handle) -> bool:
        with self._store.tx(immediate=True):
            return self._store.label(provider, subject, label, handle, self._clock.moment())

    def participant_drop(self, participant: ParticipantId) -> bool:
        with self._store.tx(immediate=True):
            if self._store.participant(participant) is None or self._store.roles(participant):
                return False
            self._store.participant_drop(participant)
            return True

    # ── ключи API ────────────────────────────────────────────────────────────
    def apikey_issue(self, participant: ParticipantId) -> KeyIssued:
        with self._store.tx(immediate=True):
            if self._store.participant(participant) is None:
                raise rows.failed(NO_PARTICIPANT)
            kid = codes.new_key_id()
            while self._store.key_taken(kid):             # и отозванные: номер ключа не выдаётся второй раз
                kid = codes.new_key_id()
            secret = codes.new_secret()
            at = self._clock.moment()
            self._store.bind(participant, "apikey", kid, at)
            self._store.key_put(kid, participant, codes.digest(secret), at)
        log.info("ключ API %s выпущен участнику %d", kid, participant)
        return KeyIssued(id=kid, key=codes.key_text(kid, secret))

    def apikey_revoke(self, key: KeyId) -> bool:
        with self._store.tx(immediate=True):
            done = self._store.key_revoke(key, self._clock.moment())
            if done:
                self._store.unbind("apikey", key)         # актора с этим ключом больше нет; запись ключа остаётся
        if done:
            log.info("ключ API %s отозван", key)
        return done

    def apikey_list(self) -> list[Key]:
        with self._store.snapshot():
            return [rows.key(r) for r in self._store.keys()]

    def apikey_verify(self, key: KeyText) -> KeyOwner:
        parsed = codes.parse_key(key)
        kid, secret = parsed if parsed is not None else ("", "")
        row = self._store.key(kid) if parsed is not None else None
        want = str(row["sha256"]) if row is not None else _NO_HASH
        same = hmac.compare_digest(codes.digest(secret).encode("ascii"), want.encode("ascii"))
        if row is None or not same or row["revoked_at"] is not None:
            raise ApiError("denied", {"why": KEY_UNKNOWN})
        if self._due(row["last_used_at"]):
            with self._store.tx():
                self._store.key_used(kid, self._clock.moment())
        return KeyOwner(actor=Actor(f"apikey:{kid}"), participant=int(row["participant_id"]))

    def _due(self, last: object) -> bool:
        if last is None:
            return True
        try:
            return self._clock.now() - datetime.fromisoformat(str(last)) >= timedelta(seconds=KEY_USED_S)
        except (ValueError, TypeError):
            return True
