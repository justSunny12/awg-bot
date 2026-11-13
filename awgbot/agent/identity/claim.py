"""claim.py — предъявление кода: одна транзакция записи от поиска до гашения.

Отказ на любом шаге откатывает всё, что этот вызов успел записать: участника,
привязку, работу достройщика — код остаётся живым. Исключение одно: код с
вышедшим сроком убирается и это коммитится, хотя ответ — отказ: мёртвый код в
базе ничего не даёт, а предъявлять его снова бессмысленно.

То, что достройщик сводит вне базы (наборы адресов, файл окружения), идёт после
коммита: обращение к службе хоста под замком записи держало бы базу, а запись,
которую потом откатили бы, уже успела бы поменять хост. Отказ такого сведения
предъявление не отменяет: оно записано, и сводить потом — дело тактов.

Неверные коды администратора считаются (`misses`) своими транзакциями, до и
после этой: отказ кода откатывает предъявление, а счёт остаётся. Отказ записи,
пока решения базы пишет второй сервер пары, в счёт не идёт, каким бы путём он
ни пришёл: код жив, и неверным его не считают.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Mapping

from awgbot.agent.identity import admin, misses, rows
from awgbot.agent.identity.api import Completes
from awgbot.agent.identity.codes import digest, purpose_of
from awgbot.agent.identity.model import (AWAY, CODE_EXPIRED, CODE_UNKNOWN, NOT_TELEGRAM, TARGET_GONE, AdminMode,
                                         Claimed, Purpose, TargetPurpose)
from awgbot.agent.identity.store import Row, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent")

TELEGRAM: Final = "telegram:"
SUBJECT_MAX: Final = 64
_MODES: Final[Mapping[str, AdminMode]] = {"first": "first", "add": "add", "replace": "replace"}
_TARGETS: Final[Mapping[str, TargetPurpose]] = {"profile": "profile", "holder": "holder"}

After = Callable[[], object] | None


def telegram_subject(actor: str | None) -> str:
    """Id Telegram актора. Из терминала или ключом API код не предъявить: их
    привязка досталась бы чужому профилю или устройству."""
    subject = actor[len(TELEGRAM):] if actor is not None and actor.startswith(TELEGRAM) else ""
    if not subject or len(subject) > SUBJECT_MAX:
        raise ApiError("denied", {"why": NOT_TELEGRAM})
    return subject


def claim(store: Store, clock: Clock, actor: Callable[[], str | None], completes: Mapping[str, Completes],
          code: str, *, label: str = "", after_admin: Callable[[], object] | None = None,
          profiled: admin.Profiled | None = None) -> Claimed:
    """`label` — подпись привязки, которую предъявление кода с целью заводит (как человек назвался
    у поставщика). `after_admin` — после кода администратора, снявшего его привязки («заменить»),
    в той же транзакции: снятое могло быть аккаунтом, которым пара называет администратора второго
    сервера. `profiled` — есть ли у участника профиль: аккаунт участника, который здесь только
    администратор второго сервера, код администратора принимает (не знаем — не принимает)."""
    subject = telegram_subject(actor())
    purpose = purpose_of(code)
    if purpose is None:
        raise rows.failed(CODE_UNKNOWN)                   # не по форме — в базу с ним не ходим
    if purpose != "admin":
        done, then = _take(store, clock, completes, subject, code, purpose, label, after_admin, profiled)
    else:
        # неверные коды администратора считаются на актора: за пределом отказ идёт до сверки кода
        who = TELEGRAM + subject
        misses.check(store, clock, who)
        try:
            done, then = _take(store, clock, completes, subject, code, purpose, label, after_admin, profiled)
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") != AWAY:   # решения пишет второй сервер: код жив
                misses.note(store, clock, who)
            raise
        misses.clear(store, clock, who)
    _settle(then, done)
    return done


def _take(store: Store, clock: Clock, completes: Mapping[str, Completes], subject: str, code: str,
          purpose: Purpose, label: str, after_admin: Callable[[], object] | None,
          profiled: admin.Profiled | None) -> tuple[Claimed, After]:
    """Транзакция предъявления: от поиска кода до его гашения."""
    sha = digest(code)
    done: Claimed | None = None
    then: After = None
    with store.tx(immediate=True):
        row = store.claim(sha)
        if row is None or row["purpose"] != purpose:
            raise rows.failed(CODE_UNKNOWN)
        expires = row["expires_at"]
        if expires is None or not clock.passed(str(expires)):
            if purpose == "admin":
                done = _admin(store, clock, subject, row, profiled)
                finish = completes.get("admin")
                then = finish(done) if finish is not None else None
            else:
                done, then = _target(store, clock, completes, subject, row, label)
            if done.dropped and after_admin is not None:
                after_admin()
        store.claim_drop(sha)                              # срок вышел: гашение коммитится вместе с выходом
    if done is None:
        raise rows.failed(CODE_EXPIRED)
    return done, then


def _settle(then: After, done: Claimed) -> None:
    """Сведение вне базы после коммита; отказ — строка журнала, предъявление остаётся."""
    if then is None:
        return
    try:
        then()
    except Exception as e:                                 # noqa: BLE001 — записанное не откатить, сведёт такт
        log.warning("код (%s) предъявлен, но сведение после записи не прошло — сведёт ближайший такт: %s",
                    done.purpose, e)


def _admin(store: Store, clock: Clock, subject: str, row: Row, profiled: admin.Profiled | None) -> Claimed:
    mode = _MODES.get(str(row["mode"]))
    if mode is None:
        raise rows.failed(CODE_UNKNOWN)                   # вид не записан — код не выпускался этим модулем
    return admin.claim(store, clock, subject, mode, profiled)


def _target(store: Store, clock: Clock, completes: Mapping[str, Completes], subject: str, row: Row,
            label: str) -> tuple[Claimed, After]:
    purpose = _TARGETS.get(str(row["purpose"]))
    target = row["target_id"]
    if purpose is None or target is None:
        raise rows.failed(CODE_UNKNOWN)
    pid = store.owner("telegram", subject)
    fresh = pid is None
    if pid is None:
        at = clock.moment()
        pid = store.participant_new(at)
        store.bind(pid, "telegram", subject, at, label=label)
    done = completes.get(purpose)
    if done is None:
        raise rows.failed(TARGET_GONE)                    # достраивать некому — цель этой сборке не открыть
    claimed = Claimed(purpose=purpose, participant=pid, fresh=fresh, target=int(target), dropped=[])
    return claimed, done(claimed)
