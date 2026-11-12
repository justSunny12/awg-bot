"""claim.py — предъявление кода: одна транзакция записи от поиска до гашения.

Отказ на любом шаге откатывает всё, что этот вызов успел записать: участника,
привязку, работу достройщика — код остаётся живым. Исключение одно: код с
вышедшим сроком убирается и это коммитится, хотя ответ — отказ: мёртвый код в
базе ничего не даёт, а предъявлять его снова бессмысленно.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.identity import admin, rows
from awgbot.agent.identity.api import Completes
from awgbot.agent.identity.codes import digest, purpose_of
from awgbot.agent.identity.model import (CODE_EXPIRED, CODE_UNKNOWN, NOT_TELEGRAM, TARGET_GONE, AdminMode, Claimed,
                                         TargetPurpose)
from awgbot.agent.identity.store import Row, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError

TELEGRAM: Final = "telegram:"
SUBJECT_MAX: Final = 64
_MODES: Final[Mapping[str, AdminMode]] = {"first": "first", "add": "add", "replace": "replace"}
_TARGETS: Final[Mapping[str, TargetPurpose]] = {"profile": "profile", "holder": "holder"}


def telegram_subject(actor: str | None) -> str:
    """Id Telegram актора. Из терминала или ключом API код не предъявить: их
    привязка досталась бы чужому профилю или устройству."""
    subject = actor[len(TELEGRAM):] if actor is not None and actor.startswith(TELEGRAM) else ""
    if not subject or len(subject) > SUBJECT_MAX:
        raise ApiError("denied", {"why": NOT_TELEGRAM})
    return subject


def claim(store: Store, clock: Clock, actor: Callable[[], str | None], completes: Mapping[str, Completes],
          code: str, *, after_admin: Callable[[], object] | None = None,
          profiled: admin.Profiled | None = None) -> Claimed:
    """`after_admin` — после кода администратора, снявшего его привязки («заменить»), в той же
    транзакции: снятое могло быть аккаунтом, которым пара называет администратора второго сервера.
    `profiled` — есть ли у участника профиль: аккаунт участника, который здесь только
    администратор второго сервера, код администратора принимает (не знаем — не принимает)."""
    subject = telegram_subject(actor())
    purpose = purpose_of(code)
    if purpose is None:
        raise rows.failed(CODE_UNKNOWN)                   # не по форме — в базу с ним не ходим
    sha = digest(code)
    with store.tx(immediate=True):
        row = store.claim(sha)
        if row is None or row["purpose"] != purpose:
            raise rows.failed(CODE_UNKNOWN)
        expires = row["expires_at"]
        if expires is None or not clock.passed(str(expires)):
            done = _admin(store, clock, subject, row, profiled) if purpose == "admin" else \
                _target(store, clock, completes, subject, row)
            if done.dropped and after_admin is not None:
                after_admin()
            store.claim_drop(sha)
            return done
        store.claim_drop(sha)                              # срок вышел: гашение коммитится вместе с выходом
    raise rows.failed(CODE_EXPIRED)


def _admin(store: Store, clock: Clock, subject: str, row: Row, profiled: admin.Profiled | None) -> Claimed:
    mode = _MODES.get(str(row["mode"]))
    if mode is None:
        raise rows.failed(CODE_UNKNOWN)                   # вид не записан — код не выпускался этим модулем
    return admin.claim(store, clock, subject, mode, profiled)


def _target(store: Store, clock: Clock, completes: Mapping[str, Completes], subject: str, row: Row) -> Claimed:
    purpose = _TARGETS.get(str(row["purpose"]))
    target = row["target_id"]
    if purpose is None or target is None:
        raise rows.failed(CODE_UNKNOWN)
    pid = store.owner("telegram", subject)
    fresh = pid is None
    if pid is None:
        at = clock.moment()
        pid = store.participant_new(at)
        store.bind(pid, "telegram", subject, at)
    done = completes.get(purpose)
    if done is None:
        raise rows.failed(TARGET_GONE)                    # достраивать некому — цель этой сборке не открыть
    claimed = Claimed(purpose=purpose, participant=pid, fresh=fresh, target=int(target), dropped=[])
    done(claimed)
    return claimed
