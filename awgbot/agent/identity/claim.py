"""claim.py — предъявление кода: одна транзакция записи от поиска до гашения.

Отказ на любом шаге откатывает всё, что этот вызов успел записать: участника, привязку, работу
достройщика — код остаётся живым. Исключение одно: код с вышедшим сроком убирается и это
коммитится, хотя ответ — отказ: мёртвый код в базе ничего не даёт, а предъявлять его снова
бессмысленно.

Достройщик (`Completes`) работает в той же транзакции и к хосту не ходит: всё, что ему нужно
свести вне базы, сводит такт его модуля после коммита.

Принятый код ставит предъявившей привязке отметку «написал адаптеру», если вызов назвал адаптер:
человек только что прислал код боту, и диалог с этим ботом открыт. Без отметки новая привязка
считалась бы «боту не писал», и всё, что ему адресовано, ждало бы следующего его сообщения.
Отметка — в той же транзакции: отказ достройщика снимает и её.

Код «первый» заводит и профиль администратора (порт `AdminProfile`) — в той же транзакции: его
отказ откатывает роль, привязку и гашение, код остаётся живым.

Неверные коды администратора считаются (`misses`) своими транзакциями, до и после этой: отказ
кода откатывает предъявление, а счёт остаётся. Отказ записи, пока решения базы пишет второй
сервер пары (`WriteHeld` ядра), — не отказ кода и в счёт не идёт: код жив, и неверным его не
считают.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Mapping

from awgbot.agent.identity import admin, misses, rows
from awgbot.agent.identity._say import Say
from awgbot.agent.identity.needs import AdminProfile, Completes
from awgbot.agent.identity.codes import digest
from awgbot.agent.identity.model import (CODE_EXPIRED, CODE_UNKNOWN, NOT_TELEGRAM, TARGET_GONE, AdminMode, Claimed,
                                         Purpose, TargetPurpose, purpose_of)
from awgbot.agent.identity.store import Row, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Bind
from awgbot.proto.errors import ApiError

TELEGRAM: Final = "telegram:"
SUBJECT_MAX: Final = 64
_MODES: Final[Mapping[str, AdminMode]] = {"first": "first", "add": "add", "replace": "replace"}
_TARGETS: Final[Mapping[str, TargetPurpose]] = {"profile": "profile", "holder": "holder"}


@dataclass(frozen=True)
class Claiming:
    """Что предъявлению нужно от исполнителя: хранилище, часы, достройщики по назначению,
    говорящий о смене доступа и профиль администратора."""
    store: Store
    clock: Clock
    completes: Mapping[TargetPurpose, Bind[Completes]]
    say: Say
    admin_profile: Bind[AdminProfile]


def telegram_subject(actor: str | None) -> str:
    """Номер Telegram актора. Из терминала код не предъявить: его привязка досталась бы чужому
    профилю или устройству."""
    subject = actor[len(TELEGRAM):] if actor is not None and actor.startswith(TELEGRAM) else ""
    if not subject or len(subject) > SUBJECT_MAX:
        raise ApiError("denied", {"why": NOT_TELEGRAM})
    return subject


def claim(c: Claiming, actor: str | None, code: str, label: str, handle: str, adapter: str | None) -> Claimed:
    subject = telegram_subject(actor)
    purpose = purpose_of(code)
    if purpose is None:
        raise rows.failed(CODE_UNKNOWN)                   # не по форме — в базу с ним не ходим
    if purpose != "admin":
        return _take(c, subject, code, purpose, label, handle, adapter)
    # неверные коды администратора считаются на актора: за пределом отказ идёт до сверки кода
    who = TELEGRAM + subject
    misses.check(c.store, c.clock, who)
    try:
        done = _take(c, subject, code, purpose, label, handle, adapter)
    except ApiError as e:
        if e.name == "failed":
            misses.note(c.store, c.clock, who)
        raise
    misses.clear(c.store, c.clock, who)
    return done


def _take(c: Claiming, subject: str, code: str, purpose: Purpose, label: str, handle: str,
          adapter: str | None) -> Claimed:
    """Транзакция предъявления: от поиска кода до его гашения. Отказ кода внутри неё (кроме
    вышедшего срока) откатывает и гашение — код остаётся живым."""
    sha = digest(code)
    done: Claimed | None = None
    with c.store.tx(immediate=True):
        row = c.store.claim(sha)
        if row is None or row["purpose"] != purpose:
            raise rows.failed(CODE_UNKNOWN)
        expires = row["expires_at"]
        if expires is None or not c.clock.passed(str(expires)):
            if purpose == "admin":
                done = _admin(c, subject, row, label, handle)
            else:
                done = _target(c, subject, row, label, handle)
            if adapter:
                c.store.mark("telegram", subject, c.clock.moment(), adapter)
        c.store.claim_drop(sha)                            # срок вышел: гашение коммитится вместе с выходом
    if done is None:
        raise rows.failed(CODE_EXPIRED)
    return done


def _admin(c: Claiming, subject: str, row: Row, label: str, handle: str) -> Claimed:
    mode = _MODES.get(str(row["mode"]))
    if mode is None:
        raise rows.failed(CODE_UNKNOWN)                   # вид не записан — код не выпускался этим модулем
    done = admin.claim(c.store, c.clock, subject, mode, label=label, handle=handle)
    if mode == "first":
        # роль только что появилась или её несёт участник установки: профиль администратора — в этой
        # же транзакции, иначе до следующего старта агента у назначенного нет «своих устройств»
        c.admin_profile.get()()
    if done.change != "same":
        # поле события — привязка, как она теперь лежит (у прежней — её имя, у новой — названное)
        bound = c.store.binding("telegram", subject)
        c.say.access_changed(done, subject, str(bound["label"]) if bound is not None else label,
                             str(bound["handle"]) if bound is not None else handle)
        c.say.changed(TELEGRAM + subject)
        # снятые «заменить» привязки уже ничьи, но бот держит их «кто я» с меню администратора до
        # первого отказа — сигнал на каждую сбрасывает её в той же транзакции
        for b in done.dropped:
            c.say.changed(f"{b.provider}:{b.subject}")
    return done


def _target(c: Claiming, subject: str, row: Row, label: str, handle: str) -> Claimed:
    purpose = _TARGETS.get(str(row["purpose"]))
    target = row["target_id"]
    if purpose is None or target is None:
        raise rows.failed(CODE_UNKNOWN)
    pid = c.store.owner("telegram", subject)
    fresh = pid is None
    if pid is None:
        at = c.clock.moment()
        pid = c.store.participant_new(at)
        c.store.bind(pid, "telegram", subject, at, label=label, handle=handle)
    place = c.completes.get(purpose)
    if place is None:
        raise rows.failed(TARGET_GONE)                    # достраивать некому — цель этой сборке не открыть
    claimed = Claimed(purpose=purpose, participant=pid, fresh=fresh, target=int(target), change=None, dropped=[])
    place.get()(claimed)
    c.say.changed(TELEGRAM + subject)
    return claimed
