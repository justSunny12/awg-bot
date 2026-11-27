"""admin.py — администратор этого сервера: кто несёт роль и какие у него привязки.

Все функции зовутся внутри транзакции записи исполнителя: решение по прочитанному здесь же и
записывается.

Три состояния администратора: роли нет ни у кого; участник установки — роль и привязка терминала
`cli:root`, привязки чата нет (администратор есть, но не назначен: писать ему некуда); назначен —
у участника с ролью есть привязка чата. Код «первый» выпускается и принимается в первых двух:
принятый при участнике установки привязывает аккаунт к нему же — к его профилю администратора и
первому устройству, выданному в терминале; ничего не переносится.
"""
from __future__ import annotations

import logging

from awgbot.agent.identity import rows
from awgbot.agent.identity.model import (ADMIN_EXISTS, NO_ADMIN, TELEGRAM_MAX, AdminChange, AdminMode, Binding,
                                         BindingRef, Claimed, Participant)
from awgbot.agent.identity.store import Store
from awgbot.agent.kernel.clock import Clock

log = logging.getLogger("awgbot.agent")

ROOT = ("cli", "root")


def appointed(store: Store, admin: int | None) -> bool:
    """Назначен — у участника с ролью есть привязка Telegram: до него можно достучаться."""
    return admin is not None and store.telegram_count(admin) > 0


def new_admin(store: Store, clock: Clock) -> int:
    """Участник с ролью `admin`; терминал хоста — ему, если терминал ничей: root установки и есть
    её первый администратор."""
    at = clock.moment()
    pid = store.participant_new(at)
    store.grant(pid, "admin")
    if not store.subject_taken(*ROOT):
        store.bind(pid, *ROOT, at)
    return pid


def _telegram_subjects(store: Store, pid: int | None) -> set[str]:
    return {b.subject for b in rows.bindings(store, pid) if b.provider == "telegram"} if pid is not None else set()


def _change(before: set[str], dropped: list[Binding], subject: str) -> AdminChange:
    """Что код изменил: снял чужие привязки — `replaced`; аккаунт уже был администратором и ничего
    не снято — `same`; у администратора уже были аккаунты — `added`; иначе — `first`."""
    if any(b.subject != subject for b in dropped):
        return "replaced"
    if subject in before:
        return "same"
    return "added" if before else "first"


def claim(store: Store, clock: Clock, subject: str, mode: AdminMode, *, label: str = "",
          handle: str = "") -> Claimed:
    """Код администратора от `telegram:<subject>`. `label`, `handle` — имя и короткое имя новой
    привязки."""
    admin = store.holder("admin")
    named = appointed(store, admin)
    if mode == "first" and named:
        raise rows.failed(ADMIN_EXISTS)
    if mode != "first" and not named:
        raise rows.failed(NO_ADMIN)
    before = _telegram_subjects(store, admin)
    bound = store.owner("telegram", subject)
    if bound is not None and bound != admin:
        raise rows.bound_elsewhere(bound)
    if bound is not None:
        # Аккаунт уже у администратора. «Добавить» ничего не меняет; «заменить» — это «оставить
        # только этот»: прочие его привязки Telegram снимаются, как при коде с нового аккаунта.
        gone: list[Binding] = []
        if mode == "replace":
            gone = [b for b in rows.bindings(store, bound) if b.provider == "telegram" and b.subject != subject]
            for b in gone:
                store.unbind(b.provider, b.subject)
            log.info("администратор: кодом (%s) оставлена одна привязка Telegram, снято прежних — %d", mode, len(gone))
        return Claimed(purpose="admin", participant=bound, fresh=False, target=None,
                       change=_change(before, gone, subject), dropped=gone)
    if mode != "replace" and admin is not None and store.telegram_count(admin) >= TELEGRAM_MAX:
        raise rows.full()
    fresh = admin is None
    pid = new_admin(store, clock) if admin is None else admin
    dropped: list[Binding] = []
    if mode == "replace":
        dropped = [b for b in rows.bindings(store, pid) if b.provider == "telegram"]
        for b in dropped:
            store.unbind(b.provider, b.subject)
    store.bind(pid, "telegram", subject, clock.moment(), label=label, handle=handle)
    log.info("администратор: привязка Telegram добавлена кодом (%s), снято прежних — %d", mode, len(dropped))
    return Claimed(purpose="admin", participant=pid, fresh=fresh, target=None,
                   change=_change(before, dropped, subject), dropped=dropped)


def ensure(store: Store, clock: Clock) -> tuple[Participant, bool]:
    """Участник с ролью `admin`: есть — он; нет — заводится участник установки. Второе — заведён ли."""
    admin = store.holder("admin")
    if admin is not None:
        return rows.must(store, admin), False
    pid = new_admin(store, clock)
    log.info("администратор: заведён участник установки %d (без привязки чата)", pid)
    return rows.must(store, pid), True


def _refs_of(bindings: list[BindingRef]) -> list[BindingRef]:
    """Названные привязки без повторов, в порядке перечня."""
    out: list[BindingRef] = []
    seen: set[tuple[str, str]] = set()
    for ref in bindings:
        if (ref.provider, ref.subject) not in seen:
            seen.add((ref.provider, ref.subject))
            out.append(ref)
    return out


def put(store: Store, clock: Clock, bindings: list[BindingRef]) -> Participant:
    """Администратор без кода: названные привязки — его, прочие его Telegram — сняты."""
    refs = _refs_of(bindings)
    if sum(1 for r in refs if r.provider == "telegram") > TELEGRAM_MAX:
        raise rows.full()
    admin = store.holder("admin")
    for ref in refs:
        owner = store.owner(ref.provider, ref.subject)
        if owner is not None and owner != admin:
            raise rows.bound_elsewhere(owner)
    pid = new_admin(store, clock) if admin is None else admin
    named = {(r.provider, r.subject) for r in refs}
    for b in rows.bindings(store, pid):
        if b.provider == "telegram" and (b.provider, b.subject) not in named:
            store.unbind(b.provider, b.subject)
    at = clock.moment()
    for ref in refs:
        if store.owner(ref.provider, ref.subject) is None:
            store.bind(pid, ref.provider, ref.subject, at, label=ref.label, handle=ref.handle)
    log.info("администратор назван без кода: участник %d, привязок Telegram — %d", pid, store.telegram_count(pid))
    return rows.must(store, pid)
